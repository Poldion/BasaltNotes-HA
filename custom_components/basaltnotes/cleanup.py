"""Removes old analyses and weekly reports from the vault, so they do not pile up for ever.

Analyses older than the set number of days and weekly reports older than the set number of weeks are moved to the
vault's trash. A report that still has suggestions waiting for a ticked box stays until they are handled. 0 keeps
everything. Nothing else in the vault is touched: instructions, memory and the house description stay.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .api import BasaltError
from .diagnose import texts_for as analysis_texts
from .learning import ReportStore
from .review import texts_for as report_texts
from .vault import AssistVault

_LOGGER = logging.getLogger(__name__)


def _created(note: dict) -> datetime | None:
    value = note.get("created") or (note.get("frontmatter") or {}).get("created")
    parsed = dt_util.parse_datetime(str(value)) if value else None
    return dt_util.as_utc(parsed) if parsed else None


def _waiting(store: ReportStore, note_id: str) -> bool:
    """Return whether a report still has suggestions that wait for a ticked box."""
    report = store.reports.get(note_id) or {}
    return any((item or {}).get("state") == "open" for item in report.get("items", {}).values())


async def _old_notes(vault: AssistVault, folder: str, before: datetime) -> list[dict]:
    try:
        notes = await vault.client.async_list_notes(vault.vault_id, folder)
    except BasaltError as err:
        _LOGGER.debug("Folder %s not readable: %s", folder, err)
        return []
    return [n for n in notes if n.get("id") and (created := _created(n)) is not None and created < before]


async def async_cleanup(
    hass: HomeAssistant,
    vault: AssistVault,
    store: ReportStore,
    analysis_days: int,
    report_weeks: int,
    now: datetime | None = None,
) -> int:
    """Move old analyses and reports to the trash; return how many notes were removed."""
    now = now or dt_util.utcnow()
    language = hass.config.language
    doomed: list[dict] = []
    if analysis_days > 0:
        doomed += await _old_notes(vault, analysis_texts(language)["folder"], now - timedelta(days=analysis_days))
    if report_weeks > 0:
        old = await _old_notes(vault, report_texts(language)["folder"], now - timedelta(weeks=report_weeks))
        doomed += [n for n in old if not _waiting(store, n["id"])]
    removed = 0
    for note in doomed:
        try:
            await vault.client.async_delete_note(vault.vault_id, note["id"])
        except BasaltError as err:
            _LOGGER.warning("Could not remove %s: %s", note.get("path") or note["id"], err)
            continue
        removed += 1
        store.reports.pop(note["id"], None)
    if removed:
        await store.async_save()
        _LOGGER.info("Removed %s old analyses and weekly reports from the vault", removed)
    return removed
