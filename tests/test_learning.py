"""Tests for applying the reviewer's suggestions and acting on ticked boxes."""

import json

from custom_components.basaltnotes.conversation_log import ConversationLog
from custom_components.basaltnotes.learning import Learner, ReportStore, parse_model_json
from custom_components.basaltnotes.review import async_create_report
from homeassistant.core import SupportsResponse

SUGGESTIONS = {
    "summary": "Die Woche lief gut.",
    "problems": [{"what": "Websuche erfunden", "example": "„Duffbein“", "cause": "falscher Name"}],
    "suggestions": [
        {
            "kind": "correction_new",
            "sure": True,
            "when": "Wenn ich etwas im Internet suchen lasse",
            "then": "Nutze script__websuche.",
            "why": "erfundenes Werkzeug",
        },
        {
            "kind": "correction_new",
            "sure": False,
            "when": "Wenn ich Gute Nacht sage",
            "then": "Schalte das Flurlicht aus.",
            "why": "einmal beobachtet",
        },
        {"kind": "automation", "sure": True, "text": "Skript websuche beschleunigen", "why": "17 s"},
        {
            "kind": "correction_replace",
            "sure": True,
            "old_when": "Wenn es die Korrektur nicht gibt",
            "when": "Wenn x",
            "then": "Tu y.",
            "why": "test",
        },
    ],
    "cleanup": ["script.handy_klingeln seit 30 Tagen ungenutzt"],
}


SITUATIONS = [
    "Wenn ich nach dem Wetter frage",
    "Wenn ich Gute Nacht sage",
    "Wenn der Müll abgeholt wird",
    "Wenn jemand klingelt",
    "Wenn ich Musik im Bad will",
]


def _ai(hass, answer):
    async def generate(call):
        return {"data": answer}

    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )


def _report(client):
    return next(n for n in client.notes.values() if n["path"].startswith("Berichte/"))


def _learned(client):
    return {
        n["title"]: n["text"] for n in client.notes.values() if n["path"].startswith("Anweisungen/Gelernt/")
    }


async def _create(hass, vault, client, answer):
    hass.config.language = "de"
    _ai(hass, answer)
    store = ReportStore(hass, "test")
    await vault.async_refresh()
    title = await async_create_report(
        hass, vault, ConversationLog(hass, "test"), "ai_task.pruefer", "", store
    )
    return store, title


async def test_sure_corrections_are_applied_the_rest_waits(hass, vault, client):
    store, _ = await _create(hass, vault, client, "```json\n" + json.dumps(SUGGESTIONS) + "\n```")

    report = _report(client)["text"]
    assert "Wenn ich etwas im Internet suchen lasse" in _learned(client)
    assert "Wenn ich Gute Nacht sage" not in _learned(client)
    assert "- [ ] Rückgängig (A1)" in report
    assert "- [ ] Übernehmen (V1)" in report  # the unsure correction
    assert "- [ ] Erledigt (V2)" in report  # automation: outside the vault
    assert "- [ ] Übernehmen (V3)" in report  # replace target missing: asked instead
    assert "1 selbst übernommen, 3 warten auf dich." in report
    assert "Websuche erfunden" in report
    assert len(store.reports) == 1


async def test_ticked_boxes_are_applied_and_undone(hass, vault, client):
    store, _ = await _create(hass, vault, client, json.dumps(SUGGESTIONS))
    note = _report(client)
    note["text"] = (
        note["text"]
        .replace("- [ ] Übernehmen (V1)", "- [x] Übernehmen (V1)")
        .replace("- [ ] Rückgängig (A1)", "- [x] Rückgängig (A1)")
        .replace("- [ ] Erledigt (V2)", "- [x] Erledigt (V2)")
    )

    handled = await Learner(hass, vault, store).async_process()

    assert handled == 3
    learned = _learned(client)
    assert learned.get("Wenn ich Gute Nacht sage") == "Schalte das Flurlicht aus."
    assert "Wenn ich etwas im Internet suchen lasse" not in learned
    text = _report(client)["text"]
    assert "übernommen am" in text and "(V1)" in text
    assert "rückgängig gemacht am" in text
    assert "erledigt am" in text
    # nothing happens twice
    assert await Learner(hass, vault, store).async_process() == 0


async def test_at_most_three_automatic_changes(hass, vault, client):
    many = {
        "summary": "x",
        "suggestions": [
            {"kind": "correction_new", "sure": True, "when": when, "then": f"Tu Schritt {i}."}
            for i, when in enumerate(SITUATIONS)
        ],
    }
    await _create(hass, vault, client, json.dumps(many))

    assert len(_learned(client)) == 3
    assert "- [ ] Übernehmen (V2)" in _report(client)["text"]


async def test_replace_and_delete_keep_a_backup(hass, vault, client):
    client.add("Anweisungen/Gelernt", "Wenn ich nach der Uhrzeit frage", "Nutze die Entität.")
    client.add("Anweisungen/Gelernt", "Wenn ich Licht sage", "Licht an.")
    plan = {
        "summary": "x",
        "suggestions": [
            {"kind": "correction_delete", "sure": True, "old_when": "Wenn ich nach der Uhrzeit frage"},
            {
                "kind": "correction_replace",
                "sure": True,
                "old_when": "Wenn ich Licht sage",
                "when": "Wenn ich Licht sage",
                "then": "Schalte das Licht im Raum ein.",
            },
        ],
    }
    store, _ = await _create(hass, vault, client, json.dumps(plan))
    assert _learned(client) == {"Wenn ich Licht sage": "Schalte das Licht im Raum ein."}

    note = _report(client)
    note["text"] = note["text"].replace("- [ ]", "- [x]")
    await Learner(hass, vault, store).async_process()

    assert _learned(client) == {
        "Wenn ich nach der Uhrzeit frage": "Nutze die Entität.",
        "Wenn ich Licht sage": "Licht an.",
    }


async def test_accepted_instruction_goes_into_its_own_note(hass, vault, client):
    plan = {"summary": "x", "suggestions": [{"kind": "instruction", "sure": True, "text": "Sprich langsam."}]}
    store, _ = await _create(hass, vault, client, json.dumps(plan))
    assert "- [ ] Übernehmen (V1)" in _report(client)["text"]  # instructions are never automatic

    note = _report(client)
    note["text"] = note["text"].replace("- [ ] Übernehmen (V1)", "- [x] Übernehmen (V1)")
    await Learner(hass, vault, store).async_process()

    extra = next(n for n in client.notes.values() if n["title"] == "Ergänzungen aus Wochenberichten")
    assert extra["path"] == "Anweisungen/Ergänzungen aus Wochenberichten.md"
    assert "- Sprich langsam." in extra["text"]


def test_json_is_found_in_prose():
    assert parse_model_json('Hier: {"summary": "a"} fertig')["summary"] == "a"
    assert parse_model_json("kein json") is None


async def test_report_gets_the_house_description(hass, vault, client):
    client.add("Hausbeschreibung", "Räume", "Das Labor ist das Arbeitszimmer.")
    asked = {}

    async def generate(call):
        asked.update(call.data)
        return {"data": json.dumps({"summary": "ok"})}

    hass.config.language = "de"
    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )
    await async_create_report(
        hass, vault, ConversationLog(hass, "test"), "ai_task.pruefer", "", ReportStore(hass, "t")
    )

    assert "Das Labor ist das Arbeitszimmer." in asked["instructions"]
