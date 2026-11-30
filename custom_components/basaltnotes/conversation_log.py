"""A local log of the assistant's conversations, the raw material of the weekly report.

Home Assistant keeps no conversation history. The log listens to the chat logs of all conversation agents and keeps
one entry per turn (what was said, which tools ran and whether they failed, the answer, how long it took) for
LOG_DAYS days in Home Assistant's own storage. Nothing of it leaves Home Assistant except the summary the report
model gets.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
import json
import logging
from typing import Any

from homeassistant.components.conversation.chat_log import ChatLogEventType, async_subscribe_chat_logs
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
LOG_DAYS = 28
MAX_TURNS = 3000
SAVE_DELAY = 30
MAX_TEXT = 400
MAX_RESULT = 200


@dataclass
class Turn:
    """One question and everything that followed until the answer."""

    conversation_id: str
    agent_id: str
    started: str
    question: str
    tools: list[dict[str, Any]] = field(default_factory=list)
    answer: str = ""
    seconds: float = 0.0

    @property
    def started_at(self) -> datetime:
        """Return when the question was asked."""
        return dt_util.parse_datetime(self.started) or dt_util.utcnow()

    @property
    def failed_tools(self) -> list[dict[str, Any]]:
        """Return the tool calls that reported an error."""
        return [t for t in self.tools if t.get("error")]


def _short(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return dt_util.parse_datetime(str(value)) or dt_util.utcnow()


def _result_error(result: dict[str, Any]) -> str | None:
    """Return why a tool call failed, or None if it worked."""
    data = result.get("data") if isinstance(result.get("data"), dict) else result
    if result.get("error") is True or (isinstance(data, dict) and data.get("error")):
        if isinstance(data, dict):
            return _short(data.get("error_text") or data.get("error") or data, MAX_RESULT)
        return "error"
    if isinstance(data, dict):
        response = data.get("response") if isinstance(data.get("response"), dict) else data
        if response.get("response_type") == "error":
            return _short(response.get("data") or response, MAX_RESULT)
        if data.get("success") is False:
            return _short(data, MAX_RESULT)
    return None


class ConversationLog:
    """Collects the turns of all conversation agents."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the log."""
        self.hass = hass
        self.turns: list[Turn] = []
        self._open: dict[str, Turn] = {}
        self._starts: dict[str, datetime] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.log")
        self._unsubscribe: Callable[[], None] | None = None

    async def async_start(self) -> None:
        """Load the stored turns and start listening."""
        if stored := await self._store.async_load():
            self.turns = [Turn(**t) for t in stored.get("turns", [])]
            self._prune()
        self._unsubscribe = async_subscribe_chat_logs(self.hass, self._on_event)

    async def async_stop(self) -> None:
        """Stop listening and save what is pending."""
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        for conversation_id in list(self._open):
            self._close(conversation_id)
        await self._store.async_save(self._data())

    def since(self, start: datetime) -> list[Turn]:
        """Return the turns that started after start."""
        return [t for t in self.turns if t.started_at >= start]

    @callback
    def _on_event(self, conversation_id: str, event_type: ChatLogEventType, data: dict[str, Any]) -> None:
        _LOGGER.debug(
            "Chat log %s: %s %s", conversation_id, event_type, (data.get("content") or {}).get("role")
        )
        try:
            if event_type == ChatLogEventType.CONTENT_ADDED:
                self._on_content(conversation_id, data.get("content") or {})
            elif event_type == ChatLogEventType.DELETED:
                # UPDATED is no end: it also comes when the prompt is set, before the answer
                self._close(conversation_id)
        except Exception:
            _LOGGER.exception("Could not log a conversation turn")

    def _on_content(self, conversation_id: str, content: dict[str, Any]) -> None:
        role = content.get("role")
        if role == "user":
            self._close(conversation_id)
            self._open[conversation_id] = Turn(
                conversation_id=conversation_id,
                agent_id="",
                started=_time(content.get("created")).isoformat(),
                question=_short(content.get("content") or "", MAX_TEXT),
            )
            self._starts[conversation_id] = _time(content.get("created"))
            return
        turn = self._open.get(conversation_id)
        if turn is None:
            return
        turn.agent_id = content.get("agent_id") or turn.agent_id
        turn.seconds = round(
            (_time(content.get("created")) - self._starts[conversation_id]).total_seconds(), 1
        )
        if role == "assistant":
            for call in content.get("tool_calls") or []:
                get = (
                    call.get
                    if isinstance(call, dict)
                    else lambda key, default=None, c=call: getattr(c, key, default)
                )
                turn.tools.append(
                    {
                        "id": get("id"),
                        "name": get("tool_name", ""),
                        "args": _short(get("tool_args", {}), MAX_RESULT),
                    }
                )
            if content.get("content"):
                turn.answer = _short(content["content"], MAX_TEXT)
            # An answer with text and without tool calls ends the turn. A new conversation is only reported as
            # finished when it expires minutes later, so waiting for that would leave the newest turns out of the
            # report. Ollama sometimes sends an empty message before the tool calls; that is no end.
            if content.get("content") and not content.get("tool_calls"):
                self._close(conversation_id)
        elif role == "tool_result":
            error = _result_error(content.get("result") or {})
            for tool in turn.tools:
                if tool.get("id") == content.get("tool_call_id"):
                    tool["error"] = error
                    break

    def _close(self, conversation_id: str) -> None:
        turn = self._open.pop(conversation_id, None)
        self._starts.pop(conversation_id, None)
        # Only conversation agents: AI tasks (the report itself, greetings) also use chat logs
        if turn is None or not turn.agent_id.startswith("conversation."):
            if turn is not None:
                _LOGGER.debug("Not logged, agent %s", turn.agent_id)
            return
        _LOGGER.debug("Logged turn of %s: %s", turn.agent_id, turn.question)
        self.turns.append(turn)
        self._prune()
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def _prune(self) -> None:
        limit = dt_util.utcnow() - timedelta(days=LOG_DAYS)
        self.turns = [t for t in self.turns if t.started_at >= limit][-MAX_TURNS:]

    def _data(self) -> dict[str, Any]:
        return {"turns": [asdict(t) for t in self.turns]}
