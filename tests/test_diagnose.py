"""Tests for the fast logbook answer and the background analysis."""

import json
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.basaltnotes import diagnose
from custom_components.basaltnotes.diagnose import Analyst, describe, find_entities
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import SupportsResponse
from homeassistant.helpers import device_registry as dr, entity_registry as er

ENTRIES = [
    {
        "when": "2026-12-01T00:08:35+01:00",
        "name": "Bettbeleuchtung",
        "entity_id": "light.bett",
        "state": "on",
        "context_name": "Bewegungslicht Schlafzimmer",
        "context_entity_id": "automation.bewegungslicht_schlafzimmer",
    },
    {
        "when": "2026-12-01T00:09:34+01:00",
        "name": "Bettbeleuchtung",
        "entity_id": "light.bett",
        "state": "off",
    },
]


def _expose(hass, entity_id, name):
    hass.states.async_set(entity_id, "off", {"friendly_name": name})
    async_expose_entity(hass, "conversation", entity_id, True)


async def test_find_entities_by_name(hass):
    hass.config.language = "de"
    _expose(hass, "light.bett", "Bettbeleuchtung")
    _expose(hass, "light.flur", "Flurlicht")
    hass.states.async_set("light.geheim", "off", {"friendly_name": "Bettlampe geheim"})

    assert find_entities(hass, "Bettbeleuchtung") == ["light.bett"]
    assert find_entities(hass, "licht im keller") == []


def test_describe_names_the_cause():
    text = describe(ENTRIES[0], diagnose.texts_for("de"))
    assert ":08:35" in text
    assert "Bettbeleuchtung: on" in text
    assert "durch Bewegungslicht Schlafzimmer" in text


async def test_analysis_is_stored_announced_and_reported(hass, vault, client):
    hass.config.language = "de"
    _expose(hass, "light.bett", "Bettbeleuchtung")
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "sat")}
    )
    er.async_get(hass).async_get_or_create(
        "assist_satellite", "test", "sat", device_id=device.id, suggested_object_id="schlafzimmer"
    )
    asked, announced, events = {}, [], []

    async def generate(call):
        asked.update(call.data)
        return {
            "data": json.dumps(
                {
                    "title": "Bett-Schaltung wirkt nicht",
                    "short": "Die Bett-Schaltung wirkt nicht.",
                    "analysis": "Weil …",
                    "suggestion": "Bypass eintragen.",
                }
            )
        }

    async def announce(call):
        announced.append(call.data)

    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register("assist_satellite", "announce", announce)
    hass.bus.async_listen("basaltnotes_analysis_done", events.append)

    async def logbook(hass_, entity_ids, hours):
        return ENTRIES

    async def automations(hass_, entity_ids, entries, related=None):
        return ["automation.bewegungslicht_schlafzimmer:", '{"use_blueprint": {}}', "Achtung: motion_bypass"]

    client.add("Hausbeschreibung", "Hausbeschreibung", "Wecker klingeln auf den Satelliten selbst.")
    analyst = Analyst(hass, vault, "ai_task.pruefer", "http://nas.local:4400")
    with (
        patch.object(diagnose, "async_logbook", logbook),
        patch.object(diagnose, "_automation_material", automations),
    ):
        title = await analyst.async_analyse(
            "Warum geht das Licht im Bett an?", ["Bettbeleuchtung"], device.id, None
        )
        await hass.async_block_till_done()

    note = next(n for n in client.notes.values() if n["title"] == title)
    assert note["path"].startswith("Analysen/")
    assert title.endswith(": Bett-Schaltung wirkt nicht")
    assert "Bypass eintragen." in note["text"]
    assert "durch Bewegungslicht Schlafzimmer" in note["text"]
    assert "Warum geht das Licht im Bett an?" in asked["instructions"]
    assert "Achtung: motion_bypass" in asked["instructions"]
    assert "HAUSBESCHREIBUNG" in asked["instructions"]
    assert "Wecker klingeln auf den Satelliten selbst." in asked["instructions"]
    assert "Jetzt ist " in asked["instructions"]
    assert announced[0]["entity_id"] == "assist_satellite.schlafzimmer"
    assert announced[0]["message"] == "Die Bett-Schaltung wirkt nicht."
    assert events[0].data["summary"] == "Die Bett-Schaltung wirkt nicht."
    assert events[0].data["url"].startswith("http://nas.local:4400/assist/note/")


async def test_analysis_needs_a_reviewer(hass, vault):
    hass.config.language = "de"
    result = Analyst(hass, vault, None, "").start("Warum?", [], None, None)
    assert result == {"started": False, "say": diagnose.texts_for("de")["not_set_up"]}


def test_blueprint_input_meaning_is_short():
    spec = {"name": "Bypass – Licht bleibt", "description": "Hält das Licht im aktuellen Zustand. " * 30}
    text = diagnose._meaning(spec)
    assert text.startswith("Bypass – Licht bleibt – Hält das Licht")
    assert len(text) <= diagnose.MAX_MEANING + 1


async def test_analysis_stops_after_the_time_limit(hass, vault, client):
    import asyncio

    hass.config.language = "de"

    async def endless(call):
        await asyncio.sleep(10)
        return {"data": "{}"}

    hass.services.async_register("ai_task", "generate_data", endless, supports_response=SupportsResponse.ONLY)

    async def nothing(*args):
        return []

    with (
        patch.object(diagnose, "ANALYSIS_TIMEOUT", 0.05),
        patch.object(diagnose, "async_logbook", nothing),
        patch.object(diagnose, "_automation_material", nothing),
    ):
        title = await Analyst(hass, vault, "ai_task.pruefer", "").async_analyse("Warum?", [], None, None)

    note = next(n for n in client.notes.values() if n["title"] == title)
    assert diagnose.texts_for("de")["timeout"] in note["text"]


async def test_routines_are_found_by_meaning(hass, smart_vault, embedder):
    hass.states.async_set("script.wecker_stellen", "off", {"friendly_name": "Wecker stellen"})
    hass.states.async_set("automation.flurlicht", "on", {"friendly_name": "Licht im Flur"})
    cache = {}

    # "Timer" and "Wecker" share no word, but the same meaning
    related = await diagnose.async_find_related(hass, "Welcher Timer klingelt morgen früh?", embedder, cache)
    assert related == ["script.wecker_stellen"]
    assert diagnose.find_related(hass, "Welcher Timer klingelt morgen früh?") == []

    calls = embedder.calls
    await diagnose.async_find_related(hass, "Welcher Timer klingelt?", embedder, cache)
    assert embedder.calls == calls + 1  # only the question, the routines come from the cache

    embedder.offline = True
    assert await diagnose.async_find_related(hass, "Wecker stellen", embedder, {}) == [
        "script.wecker_stellen"
    ]


def test_recent_conversations_show_empty_answers():
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.basaltnotes.conversation_log import Turn

    now = dt_util.utcnow()

    class Log:
        def since(self, start):
            turns = [
                Turn("c1", "conversation.glados", (now - timedelta(hours=9)).isoformat(), "Zu alt"),
                Turn(
                    "c1",
                    "conversation.glados",
                    (now - timedelta(minutes=5)).isoformat(),
                    "Verschieb den Wecker",
                    tools=[{"id": "1", "name": "script__wecker_abfragen", "args": "{}"}],
                    seconds=1.0,
                ),
                Turn(
                    "c1",
                    "conversation.glados",
                    (now - timedelta(minutes=4)).isoformat(),
                    "Licht an",
                    tools=[{"id": "2", "name": "HassTurnOn", "args": "{}", "error": "not found"}],
                    answer="Erledigt.",
                    seconds=2.0,
                ),
            ]
            return [t for t in turns if t.started_at >= start]

    t = diagnose.texts_for("de")
    lines = diagnose.conversation_lines(Log(), t, now)
    assert len(lines) == 2  # the old turn is outside the window
    assert "vor 5 min" in lines[0]
    assert "script__wecker_abfragen" in lines[0] and t["no_reply"] in lines[0]
    assert "HassTurnOn (Fehler: not found)" in lines[1] and "„Erledigt.“" in lines[1]
    assert diagnose.conversation_lines(None, t, now) == []


def test_note_title_comes_from_the_reviewer():
    question = "Warum wurden die letzten beiden Anfragen des Nutzers zwar verarbeitet, aber ohne Audioantwort beantwortet?"
    assert diagnose.note_topic("Wecker verschieben ohne Antwort.", question) == "Wecker verschieben ohne Antwort"
    assert diagnose.note_topic("Licht an/aus", question) == "Licht an aus"
    # without a title from the reviewer: the question, cut at a whole word
    topic = diagnose.note_topic(None, question)
    assert topic.endswith("…") and len(topic) <= diagnose.MAX_TITLE
    assert topic == "Warum wurden die letzten beiden Anfragen des Nutzers zwar…"
    assert diagnose.note_topic("", "Warum?") == "Warum"
