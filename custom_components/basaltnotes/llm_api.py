"""LLM APIs: bring the vault into the prompt and give the assistant its memory tools."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.components.conversation.chat_log import current_chat_log
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, device_registry as dr, llm

from .api import BasaltError
from .const import DOMAIN, LLM_API_ASSIST_ID, LLM_API_ID
from .diagnose import async_what_happened, texts_for as diagnose_texts
from .triggers import async_find_trigger
from .vault import AssistVault


class _VaultTool(llm.Tool):
    """A tool that works on the vault."""

    integration = DOMAIN

    def __init__(self, vault: AssistVault) -> None:
        """Initialize the tool."""
        self.vault = vault

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult | dict[str, Any]:
        """Run the tool; a server problem is reported to the model, so it can tell the user."""
        self.hass = hass
        try:
            return llm.ToolResult(data=await self._async_run(tool_input.tool_args))
        except BasaltError as err:
            return llm.ToolResult(data={"ok": False, "error": str(err)}, error=True)

    async def _async_run(self, args: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class RememberTool(_VaultTool):
    """Store a fact."""

    name = "remember"
    annotations = llm.ToolAnnotations(destructive=False, idempotent=True)

    def __init__(self, vault: AssistVault) -> None:
        """Initialize the tool."""
        super().__init__(vault)
        self.description = vault.texts["remember"]
        self.parameters = probatio.Schema(
            {probatio.Required("text", description=vault.texts["remember_text"]): str}
        )

    async def _async_run(self, args: dict[str, Any]) -> dict[str, Any]:
        await self.vault.async_remember(args["text"])
        return {"ok": True}


class RecallTool(_VaultTool):
    """Search the facts."""

    name = "recall"
    annotations = llm.ToolAnnotations(read_only=True, destructive=False, idempotent=True)

    def __init__(self, vault: AssistVault) -> None:
        """Initialize the tool."""
        super().__init__(vault)
        self.description = vault.texts["recall"]
        self.parameters = probatio.Schema(
            {probatio.Optional("query", description=vault.texts["recall_query"]): str}
        )

    async def _async_run(self, args: dict[str, Any]) -> dict[str, Any]:
        facts, total = await self.vault.async_recall(args.get("query"))
        return {"facts": facts, "total": total}


class ForgetTool(_VaultTool):
    """Delete a fact."""

    name = "forget"

    def __init__(self, vault: AssistVault) -> None:
        """Initialize the tool."""
        super().__init__(vault)
        self.description = vault.texts["forget"]
        self.parameters = probatio.Schema(
            {probatio.Required("text", description=vault.texts["forget_text"]): str}
        )

    async def _async_run(self, args: dict[str, Any]) -> dict[str, Any]:
        deleted, facts = await self.vault.async_forget(args["text"])
        return {"ok": deleted, "deleted" if deleted else "candidates": facts}


class LearnInstructionTool(_VaultTool):
    """Store a correction."""

    name = "learn_instruction"
    annotations = llm.ToolAnnotations(idempotent=True)

    def __init__(self, vault: AssistVault) -> None:
        """Initialize the tool."""
        super().__init__(vault)
        self.description = vault.texts["learn"]
        self.parameters = probatio.Schema(
            {
                probatio.Required("when", description=vault.texts["learn_when"]): str,
                probatio.Required("then", description=vault.texts["learn_then"]): str,
            }
        )

    async def _async_run(self, args: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {"ok": True}
        if replaced := await self.vault.async_learn(args["when"], args["then"]):
            result["replaced"] = replaced
        if wording := await async_find_trigger(self.hass, args["when"], self.hass.config.language):
            result["warning"] = self.vault.texts["trigger_warning"].format(wording=wording)
        return result


class ForgetInstructionTool(_VaultTool):
    """Delete a correction."""

    name = "forget_instruction"

    def __init__(self, vault: AssistVault) -> None:
        """Initialize the tool."""
        super().__init__(vault)
        self.description = vault.texts["forget_learned"]
        self.parameters = probatio.Schema(
            {probatio.Required("when", description=vault.texts["forget_learned_when"]): str}
        )

    async def _async_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": await self.vault.async_forget_learned(args["when"])}


def _area_of(hass: HomeAssistant, device_id: str | None) -> str | None:
    if device_id and (device := dr.async_get(hass).async_get(device_id)):
        return device.area_id
    return None


class WhatHappenedTool(llm.Tool):
    """Fast: what happened to a device and who or what caused it (logbook)."""

    name = "what_happened"
    integration = DOMAIN
    annotations = llm.ToolAnnotations(read_only=True, destructive=False, idempotent=True)

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the tool."""
        texts = diagnose_texts(hass.config.language)
        self.description = texts["what_tool"]
        self.parameters = probatio.Schema(
            {
                probatio.Required("name", description=texts["what_name"]): str,
                probatio.Optional("hours", description=texts["what_hours"]): probatio.Coerce(int),
            }
        )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        """Look it up in the logbook."""
        hours = max(1, min(168, int(tool_input.tool_args.get("hours") or 24)))
        data = await async_what_happened(
            hass, tool_input.tool_args["name"], hours, _area_of(hass, llm_context.device_id)
        )
        return llm.ToolResult(data=data, error="error" in data)


class DeepAnalysisTool(llm.Tool):
    """Slow: hand a question to the reviewer, who analyses logbook and automations in the background."""

    name = "deep_analysis"
    integration = DOMAIN
    annotations = llm.ToolAnnotations(read_only=True, destructive=False, idempotent=False)

    def __init__(self, hass: HomeAssistant, vault: AssistVault) -> None:
        """Initialize the tool."""
        texts = diagnose_texts(hass.config.language)
        self.vault = vault
        self.description = texts["deep_tool"]
        self.parameters = probatio.Schema(
            {
                probatio.Required("question", description=texts["deep_question"]): str,
                probatio.Optional("names", description=texts["deep_names"]): [str],
            }
        )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        """Start the analysis; the result comes later."""
        analyst = getattr(self.vault, "analyst", None)
        if analyst is None:
            return llm.ToolResult(
                data={"started": False, "say": diagnose_texts(hass.config.language)["not_set_up"]}, error=True
            )
        args = tool_input.tool_args
        data = analyst.start(
            args["question"],
            list(args.get("names") or []),
            llm_context.device_id,
            _area_of(hass, llm_context.device_id),
        )
        return llm.ToolResult(data=data, error=not data["started"])


def _current_question() -> str | None:
    """Return what the user just said; Home Assistant adds it to the chat log before asking for the prompt."""
    chat_log = current_chat_log.get()
    if chat_log is None:
        return None
    return next((c.content for c in reversed(chat_log.content) if c.role == "user"), None)


def _rooms(hass: HomeAssistant, device_id: str | None) -> tuple[str | None, dict[str, set[str]]]:
    """Return the room of the device that heard the question and the names of every room."""
    areas = ar.async_get(hass)
    rooms = {
        area.id: {name.casefold() for name in (area.name, *area.aliases) if name and len(name) >= 3}
        for area in areas.async_list_areas()
    }
    here = None
    if device_id and (device := dr.async_get(hass).async_get(device_id)):
        here = device.area_id
    return here, rooms


class BasaltLLMAPI(llm.API):
    """The vault as an LLM API, optionally together with the Assist tools."""

    def __init__(
        self, hass: HomeAssistant, vault: AssistVault, *, api_id: str, name: str, with_assist: bool
    ) -> None:
        """Initialize the API."""
        super().__init__(hass=hass, id=api_id, name=name)
        self.vault = vault
        self.with_assist = with_assist

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        """Return the prompt and the tools for one conversation."""
        here, rooms = _rooms(self.hass, llm_context.device_id)
        prompt = await self.vault.async_get_prompt(_current_question(), here=here, rooms=rooms)
        tools: list[llm.Tool] = [
            tool(self.vault)
            for tool in (
                RememberTool,
                RecallTool,
                ForgetTool,
                LearnInstructionTool,
                ForgetInstructionTool,
            )
        ]
        tools += [WhatHappenedTool(self.hass), DeepAnalysisTool(self.hass, self.vault)]
        serializer = None
        if self.with_assist:
            assist = await llm.async_get_api(self.hass, llm.LLM_API_ASSIST, llm_context)
            prompt = f"{assist.api_prompt}\n\n{prompt}"
            tools = [*assist.tools, *tools]
            serializer = assist.custom_serializer
        return llm.APIInstance(
            api=self,
            api_prompt=prompt,
            llm_context=llm_context,
            tools=tools,
            custom_serializer=serializer,
        )


def async_register_apis(hass: HomeAssistant, vault: AssistVault) -> list:
    """Register both APIs and return the functions that remove them again."""
    return [
        llm.async_register_api(
            hass,
            BasaltLLMAPI(hass, vault, api_id=LLM_API_ID, name="BasaltNotes", with_assist=False),
        ),
        llm.async_register_api(
            hass,
            BasaltLLMAPI(
                hass, vault, api_id=LLM_API_ASSIST_ID, name="Assist + BasaltNotes", with_assist=True
            ),
        ),
    ]
