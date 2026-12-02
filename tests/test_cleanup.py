"""Tests for removing old analyses and weekly reports."""

from datetime import datetime, timezone

from custom_components.basaltnotes.cleanup import async_cleanup
from custom_components.basaltnotes.learning import ReportStore

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


async def test_old_analyses_and_reports_go(hass, vault, client):
    hass.config.language = "de"
    old_analysis = client.add("Analysen", "Analyse alt", "x", created="2026-10-01T10:00:00+02:00")
    new_analysis = client.add("Analysen", "Analyse neu", "x", created="2026-11-20T10:00:00+01:00")
    old_report = client.add("Berichte", "Wochenbericht alt", "x", created="2026-04-01T03:00:00+02:00")
    waiting_report = client.add("Berichte", "Wochenbericht wartet", "x", created="2026-04-08T03:00:00+02:00")
    new_report = client.add("Berichte", "Wochenbericht neu", "x", created="2026-11-29T03:00:00+01:00")
    memory = client.add("Gedächtnis", "Uralt", "x", created="2020-01-01T00:00:00+01:00")
    store = ReportStore(hass, "test")
    store.reports = {
        old_report: {"title": "alt", "created": "2026-04-01", "items": {"V1": {"state": "done"}}},
        waiting_report: {"title": "wartet", "created": "2026-04-08", "items": {"V1": {"state": "open"}}},
    }

    removed = await async_cleanup(hass, vault, store, 30, 26, now=NOW)

    assert removed == 2
    assert old_analysis not in client.notes and old_report not in client.notes
    assert {new_analysis, waiting_report, new_report, memory} <= set(client.notes)
    assert old_report not in store.reports and waiting_report in store.reports


async def test_zero_keeps_everything(hass, vault, client):
    hass.config.language = "de"
    client.add("Analysen", "Analyse alt", "x", created="2020-01-01T00:00:00+01:00")
    client.add("Berichte", "Wochenbericht alt", "x", created="2020-01-01T00:00:00+01:00")
    client.add("Analysen", "Ohne Datum", "x")

    assert await async_cleanup(hass, vault, ReportStore(hass, "test"), 0, 0, now=NOW) == 0
    assert len(client.notes) == 3


async def test_english_folders(hass, vault, client):
    hass.config.language = "en"
    client.add("Analyses", "Old", "x", created="2026-01-01T00:00:00+00:00")
    client.add("Analysen", "Alt", "x", created="2026-01-01T00:00:00+00:00")

    assert await async_cleanup(hass, vault, ReportStore(hass, "test"), 30, 26, now=NOW) == 1
    assert [n["title"] for n in client.notes.values()] == ["Alt"]
