"""Tests for asking the model for JSON and storing notes robustly."""

from unittest.mock import patch

import pytest

from custom_components.basaltnotes import modelio
from custom_components.basaltnotes.api import BasaltConnectionError
from custom_components.basaltnotes.learning import parse_model_json, repair_model_json
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError


def test_german_quotes_and_stray_quotes_are_repaired():
    broken = (
        '{"summary": "Sechs Anfragen endeten ohne Antwort („–"), sonst gut.",\n'
        ' "problems": [{"what": "Druckerlicht: name \\"Lichtschlauch" übergeben.", "cause": "x"}]}'
    )
    data = parse_model_json(broken)
    assert data is not None
    assert data["summary"].startswith("Sechs Anfragen endeten ohne Antwort („–“)")
    assert data["problems"][0]["what"] == 'Druckerlicht: name "Lichtschlauch" übergeben.'


def test_valid_json_is_left_alone():
    text = '{"a": "b \\"c\\""}'
    assert repair_model_json(text) == text


async def test_structured_answer_is_used(hass):
    asked = []

    async def generate(call):
        asked.append(dict(call.data))
        return {"data": {"summary": "gut", "problems": []}}

    hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
    data, raw = await modelio.async_ask_json(hass, "ai_task.x", "t", "do it", {"summary": modelio.text_field("s")})
    assert data == {"summary": "gut", "problems": []}
    assert "structure" in asked[0]
    assert '"summary": "gut"' in raw


async def test_falls_back_to_free_text(hass):
    asked = []

    async def generate(call):
        asked.append(dict(call.data))
        if "structure" in call.data:
            raise HomeAssistantError("structured output not supported")
        return {"data": 'Hier: {"summary": "frei („ok")"}'}

    hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
    data, raw = await modelio.async_ask_json(hass, "ai_task.x", "t", "do it", {"summary": modelio.text_field("s")})
    assert len(asked) == 2 and "structure" not in asked[1]
    assert data == {"summary": "frei („ok“)"}


async def test_note_is_saved_again_after_a_pause():
    calls = []

    class Client:
        async def async_create_note(self, vault, folder, title, body):
            calls.append(title)
            if len(calls) < 3:
                raise BasaltConnectionError("refused")
            return {"id": "n1"}

    with patch.object(modelio, "SAVE_WAIT", 0):
        assert await modelio.async_create_note_retry(Client(), "v", "Berichte", "B", "x") == {"id": "n1"}
    assert len(calls) == 3

    class Down:
        async def async_create_note(self, *args):
            raise BasaltConnectionError("refused")

    with patch.object(modelio, "SAVE_WAIT", 0), pytest.raises(BasaltConnectionError):
        await modelio.async_create_note_retry(Down(), "v", "Berichte", "B", "x")


async def test_cut_off_structured_answer_is_asked_again(hass):
    asked = []

    async def generate(call):
        asked.append(dict(call.data))
        if "structure" in call.data:
            return {"data": {"summary": "Sechs Anfragen ohne Antwort („–", "problems": []}}
        return {"data": '{"summary": "Sechs Anfragen ohne Antwort („–"), sonst gut.", "problems": [{"what": "x"}]}'}

    hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
    data, _ = await modelio.async_ask_json(hass, "ai_task.x", "t", "do it", {"summary": modelio.text_field("s")})
    assert len(asked) == 2
    assert data["summary"] == "Sechs Anfragen ohne Antwort („–“), sonst gut."
    assert data["problems"] == [{"what": "x"}]
