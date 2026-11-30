"""Tests for the conversation log and the weekly report."""

from datetime import timedelta

from custom_components.basaltnotes.conversation_log import ConversationLog
from custom_components.basaltnotes.review import async_create_report, build_material
from homeassistant.components.conversation.chat_log import ChatLogEventType
from homeassistant.core import SupportsResponse
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util

AGENT = "conversation.glados"


def _turn(log, conversation_id, question, tools=(), answer="Erledigt.", agent=AGENT, start=None):
    start = start or dt_util.utcnow()
    log._on_event(
        conversation_id,
        ChatLogEventType.CONTENT_ADDED,
        {"content": {"role": "user", "content": question, "created": start}},
    )
    calls = [
        llm.ToolInput(tool_name=name, tool_args=args, id=f"{conversation_id}-{i}")
        for i, (name, args, _) in enumerate(tools)
    ]
    if calls:
        log._on_event(
            conversation_id,
            ChatLogEventType.CONTENT_ADDED,
            {
                "content": {
                    "role": "assistant",
                    "agent_id": agent,
                    "tool_calls": calls,
                    "created": start + timedelta(seconds=1),
                }
            },
        )
        for call, (_, _, result) in zip(calls, tools, strict=True):
            log._on_event(
                conversation_id,
                ChatLogEventType.CONTENT_ADDED,
                {
                    "content": {
                        "role": "tool_result",
                        "agent_id": agent,
                        "tool_call_id": call.id,
                        "tool_name": call.tool_name,
                        "result": result,
                        "created": start + timedelta(seconds=2),
                    }
                },
            )
    log._on_event(
        conversation_id,
        ChatLogEventType.CONTENT_ADDED,
        {
            "content": {
                "role": "assistant",
                "agent_id": agent,
                "content": answer,
                "created": start + timedelta(seconds=3),
            }
        },
    )
    log._on_event(conversation_id, ChatLogEventType.UPDATED, {})


async def test_log_keeps_turns_of_conversation_agents_only(hass):
    log = ConversationLog(hass, "test")
    _turn(
        log,
        "c1",
        "Licht aus",
        [("HassTurnOff", {"name": "Licht"}, {"data": {"success": True}, "error": False})],
    )
    _turn(log, "c2", "Bericht", answer="Text", agent="ai_task.pruefer")

    assert len(log.turns) == 1
    turn = log.turns[0]
    assert turn.question == "Licht aus"
    assert turn.tools[0]["name"] == "HassTurnOff"
    assert not turn.failed_tools
    assert turn.answer == "Erledigt."
    assert turn.seconds == 3.0


async def test_log_marks_failed_tools(hass):
    log = ConversationLog(hass, "test")
    failed = {"data": {"error": "MatchFailedError", "error_text": "Kein Gerät Gästemodus"}, "error": True}
    _turn(log, "c1", "Gästemodus an", [("HassTurnOn", {"name": "Gästemodus"}, failed)])

    assert log.turns[0].failed_tools[0]["error"] == "Kein Gerät Gästemodus"


async def test_material_finds_failures_corrections_and_unused_scripts(hass, vault, client):
    hass.config.language = "de"
    client.add("Anweisungen/Gelernt", "Wenn ich Gute Nacht sage", "Bett-Schaltung an")
    client.add("Anweisungen", "Persona", "Du bist GLaDOS.")
    await vault.async_refresh()
    hass.states.async_set("script.alt", "off", {"friendly_name": "Alt", "last_triggered": None})
    log = ConversationLog(hass, "test")
    failed = {"data": {"error": "MatchFailedError", "error_text": "Kein Gerät"}, "error": True}
    _turn(log, "c1", "Gästemodus an", [("HassTurnOn", {"name": "Gästemodus"}, failed)], answer="Ist an.")
    _turn(log, "c1", "Nein, das war falsch", answer="Entschuldigung.")

    material = build_material(hass, vault, log.turns, dt_util.utcnow())

    assert "HassTurnOn: 1, 1" in material
    assert "Kein Gerät" in material
    assert "„Nein, das war falsch“" in material
    assert "Wenn ich Gute Nacht sage: Bett-Schaltung an" in material
    assert "Du bist GLaDOS." in material


async def test_report_is_written_into_the_vault(hass, vault, client):
    hass.config.language = "de"
    asked = {}

    async def generate(call):
        asked.update(call.data)
        return {"data": "## Kurzfassung\nAlles gut."}

    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )
    log = ConversationLog(hass, "test")
    _turn(log, "c1", "Wie spät ist es?", answer="Zwölf.")

    events = []
    hass.bus.async_listen("basaltnotes_report_created", events.append)
    title = await async_create_report(hass, vault, log, "ai_task.pruefer", "http://nas.local:4400/")
    await hass.async_block_till_done()

    note = next(n for n in client.notes.values() if n["title"] == title)
    assert note["path"].startswith("Berichte/")
    assert title.startswith("Wochenbericht ")
    assert "Alles gut." in note["text"]
    assert "„Wie spät ist es?“" in note["text"]
    assert asked["entity_id"] == "ai_task.pruefer"
    assert "neutraler Prüfer" in asked["instructions"]
    assert events[0].data["title"] == title
    assert events[0].data["summary"].startswith("Alles gut.")
    assert "kein lesbares JSON" in note["text"]
    assert events[0].data["url"] == f"http://nas.local:4400/assist/note/{note['id']}"

    second = await async_create_report(hass, vault, log, "ai_task.pruefer")
    assert second != title


async def test_turn_is_logged_as_soon_as_the_answer_is_there(hass):
    log = ConversationLog(hass, "test")
    start = dt_util.utcnow()
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {"content": {"role": "user", "content": "Hallo", "created": start}},
    )
    # Home Assistant reports UPDATED when the prompt is set, before the answer
    log._on_event("c1", ChatLogEventType.UPDATED, {})
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {
            "content": {
                "role": "assistant",
                "agent_id": AGENT,
                "content": "Hallo, Testsubjekt.",
                "created": start,
            }
        },
    )

    assert [t.answer for t in log.turns] == ["Hallo, Testsubjekt."]


async def test_empty_message_before_tool_calls_does_not_end_the_turn(hass):
    log = ConversationLog(hass, "test")
    start = dt_util.utcnow()
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {"content": {"role": "user", "content": "Was steht auf der Liste?", "created": start}},
    )
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {"content": {"role": "assistant", "agent_id": AGENT, "content": "", "created": start}},
    )
    call = llm.ToolInput(tool_name="todo_get_items", tool_args={}, id="t1")
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {"content": {"role": "assistant", "agent_id": AGENT, "tool_calls": [call], "created": start}},
    )
    assert log.turns == []
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {
            "content": {
                "role": "tool_result",
                "agent_id": AGENT,
                "tool_call_id": "t1",
                "tool_name": "todo_get_items",
                "result": {"data": {"items": []}, "error": False},
                "created": start,
            }
        },
    )
    log._on_event(
        "c1",
        ChatLogEventType.CONTENT_ADDED,
        {
            "content": {
                "role": "assistant",
                "agent_id": AGENT,
                "content": "Die Liste ist leer.",
                "created": start,
            }
        },
    )

    assert [(t.answer, [x["name"] for x in t.tools]) for t in log.turns] == [
        ("Die Liste ist leer.", ["todo_get_items"])
    ]
