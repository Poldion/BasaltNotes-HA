"""Talking to the reviewer model and storing its notes, robust against the model and the vault.

- The weekly report and the analysis ask the AI Task entity for a fixed structure (Home Assistant passes it to the
  model as a JSON schema), so the answer is valid JSON whatever model is behind it. If the entity or the model
  cannot keep to the structure, the same request is made again as free text.
- Free text is read with `parse_model_json`, which also repairs a common slip: German quotes closed with a straight
  quote („…") break the JSON.
- A note is created again after a pause if the vault cannot be reached (for example while BasaltNotes restarts),
  instead of throwing the finished report away.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .api import BasaltConnectionError
from .learning import parse_model_json

_LOGGER = logging.getLogger(__name__)

SAVE_ATTEMPTS = 3
SAVE_WAIT = 60


def text_field(description: str, required: bool = False, multiline: bool = False) -> dict[str, Any]:
    """Return a structure field holding text."""
    return {"description": description, "required": required, "selector": {"text": {"multiline": multiline}}}


def looks_cut(value: Any) -> bool:
    """Return whether a structured answer holds a German quote that was never closed („ without “)."""
    if isinstance(value, str):
        return value.count("„") > value.count("“")
    if isinstance(value, dict):
        return any(looks_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(looks_cut(v) for v in value)
    return False


async def async_ask_json(
    hass: HomeAssistant, entity_id: str, task_name: str, instructions: str, structure: dict[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    """Ask the AI Task entity; return the answer as a dict (or None) and as text for the note."""

    async def ask(with_structure: bool) -> Any:
        data: dict[str, Any] = {"task_name": task_name, "entity_id": entity_id, "instructions": instructions}
        if with_structure:
            data["structure"] = structure
        response = await hass.services.async_call(
            "ai_task", "generate_data", data, blocking=True, return_response=True
        )
        return (response or {}).get("data")

    try:
        result = await ask(True)
        if isinstance(result, dict) and looks_cut(result):
            # The model closed a German quote with a straight quote; in the fixed structure that ends the text and
            # the rest of the answer is left empty. As free text the quote can be repaired.
            _LOGGER.warning("The structured answer looks cut off at a quote; asking again as free text")
            result = await ask(False)
    except (HomeAssistantError, vol.Invalid, ValueError) as err:
        _LOGGER.warning("The model did not answer in the fixed structure (%s); asking again as free text", err)
        result = await ask(False)
    if isinstance(result, dict):
        return result, json.dumps(result, ensure_ascii=False, indent=1)
    raw = str(result or "").strip()
    return (parse_model_json(raw) if raw else None), raw


async def async_create_note_retry(client: Any, vault_id: str, folder: str, title: str, body: str) -> dict[str, Any]:
    """Create a note; if the vault is unreachable, try again after a pause."""
    for attempt in range(1, SAVE_ATTEMPTS + 1):
        try:
            return await client.async_create_note(vault_id, folder, title, body)
        except BasaltConnectionError as err:
            if attempt == SAVE_ATTEMPTS:
                raise
            _LOGGER.warning(
                "The vault is not reachable (%s); trying again in %s s (%s/%s)", err, SAVE_WAIT, attempt, SAVE_ATTEMPTS
            )
            await asyncio.sleep(SAVE_WAIT)
    raise RuntimeError("unreachable")
