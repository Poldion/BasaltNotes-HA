"""Learning from the weekly report: apply what is clearly right, ask about the rest.

The reviewer returns its suggestions as JSON. Corrections it is sure about (at most MAX_AUTO per report) are applied
right away and listed with an "undo" checkbox; everything else is listed with an "apply" checkbox (or "done" for
things outside the vault, such as scripts or devices). Ticking a box in BasaltNotes is picked up at the next refresh.
Hand-written instructions are never changed automatically; an accepted instruction is added to its own note.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import BasaltError
from .const import DOMAIN

if TYPE_CHECKING:
    from .vault import AssistVault

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
MAX_AUTO = 3
KEEP_REPORTS = 8
CORRECTION_KINDS = ("correction_new", "correction_replace", "correction_delete")
VAULT_KINDS = (*CORRECTION_KINDS, "instruction")
CHECKED = re.compile(r"^\s*[-*] \[[xX]\] [^\n]*\(([AV]\d+)\)\s*$", re.MULTILINE)

TEXTS = {
    "de": {
        "auto": "## Selbst übernommen",
        "waiting": "## Wartet auf dich",
        "undo": "Rückgängig",
        "apply": "Übernehmen",
        "done": "Erledigt",
        "applied": "übernommen am {date}",
        "undone": "rückgängig gemacht am {date}",
        "marked": "erledigt am {date}",
        "failed": "nicht möglich: {reason}",
        "why": "Warum",
        "unsure": "unsicher",
        "outside": "Das setzt die Integration nicht selbst um.",
        "instruction_note": "Ergänzungen aus Wochenberichten",
        "kinds": {
            "correction_new": "Neue Korrektur",
            "correction_replace": "Korrektur ändern",
            "correction_delete": "Korrektur löschen",
            "instruction": "Anweisung ergänzen",
            "exposure": "Assist-Freigabe",
            "automation": "Skript oder Automation",
            "device": "Gerät prüfen",
        },
        "not_found": "die Korrektur „{when}“ gibt es nicht",
    },
    "en": {
        "auto": "## Applied by the reviewer",
        "waiting": "## Waiting for you",
        "undo": "Undo",
        "apply": "Apply",
        "done": "Done",
        "applied": "applied on {date}",
        "undone": "undone on {date}",
        "marked": "done on {date}",
        "failed": "not possible: {reason}",
        "why": "Why",
        "unsure": "unsure",
        "outside": "The integration does not do this itself.",
        "instruction_note": "Additions from weekly reports",
        "kinds": {
            "correction_new": "New correction",
            "correction_replace": "Change correction",
            "correction_delete": "Delete correction",
            "instruction": "Add instruction",
            "exposure": "Assist exposure",
            "automation": "Script or automation",
            "device": "Check device",
        },
        "not_found": "there is no correction “{when}”",
    },
}


def texts_for(language: str) -> dict[str, Any]:
    """Return the texts for a Home Assistant language."""
    return TEXTS["de"] if language.lower().startswith("de") else TEXTS["en"]


@dataclass
class Suggestion:
    """One suggestion of the reviewer."""

    kind: str
    sure: bool = False
    when: str = ""
    then: str = ""
    old_when: str = ""
    text: str = ""
    why: str = ""
    # filled in when it is applied: how to undo it
    backup: dict[str, Any] = field(default_factory=dict)
    state: str = "open"

    @classmethod
    def from_model(cls, data: dict[str, Any]) -> Suggestion | None:
        """Build a suggestion from the model's JSON; None if it is unusable."""
        kind = str(data.get("kind") or "").strip()
        if kind not in TEXTS["en"]["kinds"]:
            return None
        item = cls(
            kind=kind,
            sure=data.get("sure") is True,
            when=str(data.get("when") or "").strip(),
            then=str(data.get("then") or "").strip(),
            old_when=str(data.get("old_when") or "").strip(),
            text=str(data.get("text") or "").strip(),
            why=str(data.get("why") or "").strip(),
        )
        if kind in ("correction_new", "correction_replace") and not (item.when and item.then):
            return None
        if kind in ("correction_replace", "correction_delete") and not (item.old_when or item.when):
            return None
        if kind not in CORRECTION_KINDS and not item.text:
            return None
        return item


# German quotes closed with a straight quote („…") end the JSON string early; close them with “ instead
_GERMAN_QUOTE = re.compile(r'„([^„“”"\n]{0,400})"')


MAX_REPAIRS = 50


def repair_model_json(text: str) -> str:
    """Repair slips models make in JSON: German quotes closed with a straight quote („…"), and straight quotes inside
    a string that end it too early (the parser then expects a comma or colon right after them; that quote is
    escaped and the text read again)."""
    text = _GERMAN_QUOTE.sub(lambda m: f"„{m.group(1)}“", text)
    for _ in range(MAX_REPAIRS):
        try:
            json.loads(text)
            return text
        except json.JSONDecodeError as err:
            if not err.msg.startswith(("Expecting ',' delimiter", "Expecting ':' delimiter")):
                return text
            quote = text.rfind('"', 0, err.pos)
            if quote <= 0 or text[quote - 1] == "\\":
                return text
            text = text[:quote] + '\\"' + text[quote + 1 :]
    return text


def parse_model_json(text: str) -> dict[str, Any] | None:
    """Return the JSON object the model wrote, also when it is wrapped in a code block or prose or has slips."""
    text = text.strip()
    candidates = [text]
    if fenced := re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL):
        candidates.insert(0, fenced.group(1))
    if (start := text.find("{")) != -1 and (end := text.rfind("}")) > start:
        candidates.append(text[start : end + 1])
    candidates += [repaired for c in candidates if (repaired := repair_model_json(c)) != c]
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


HOUSE_FOLDER = {"de": "Hausbeschreibung", "en": "House description"}
HOUSE_HEADING = {
    "de": "HAUSBESCHREIBUNG (Wissen des Besitzers über sein Zuhause; gilt als zutreffend):",
    "en": "HOUSE DESCRIPTION (what the owner knows about the home; take it as true):",
}
MAX_HOUSE = 8000


async def async_house_description(vault: AssistVault, language: str) -> str:
    """Return the notes of the house description folder for the reviewer, or "" if there are none.

    The assistant itself does not get them: they would make every prompt longer.
    """
    lang = "de" if language.lower().startswith("de") else "en"
    try:
        notes = await vault.client.async_list_notes(vault.vault_id, HOUSE_FOLDER[lang])
        texts = [
            (await vault.client.async_get_note_text(vault.vault_id, note["id"])).strip()
            for note in sorted(notes, key=lambda n: n.get("path", ""))
        ]
    except BasaltError as err:
        _LOGGER.debug("No house description: %s", err)
        return ""
    body = "\n\n".join(text for text in texts if text)
    return f"{HOUSE_HEADING[lang]}\n{body[:MAX_HOUSE]}" if body else ""


class ReportStore:
    """Remembers the suggestions of the latest reports, so ticked boxes can be acted on."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the store."""
        self.reports: dict[str, dict[str, Any]] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.reports")

    async def async_load(self) -> None:
        """Load the stored reports."""
        self.reports = (await self._store.async_load() or {}).get("reports", {})

    async def async_save(self) -> None:
        """Save, keeping only the newest reports."""
        newest = sorted(self.reports.items(), key=lambda kv: kv[1].get("created", ""))[-KEEP_REPORTS:]
        self.reports = dict(newest)
        await self._store.async_save({"reports": self.reports})


class Learner:
    """Applies suggestions to the vault and renders the report sections."""

    def __init__(self, hass: HomeAssistant, vault: AssistVault, store: ReportStore) -> None:
        """Initialize."""
        self.hass = hass
        self.vault = vault
        self.store = store
        self.t = texts_for(hass.config.language)

    # ---- applying ----

    def _learned_note(self, when: str):
        return self.vault._find_learned(when)

    async def async_apply(self, item: Suggestion) -> str | None:
        """Apply one suggestion to the vault; return why it failed, or None."""
        vault = self.vault
        await vault.async_refresh()
        if item.kind == "correction_new":
            old = self._learned_note(item.when)
            item.backup = {"old": {"title": old.title, "text": old.text}} if old else {}
            await vault.async_learn(item.when, item.then)
            item.backup["when"] = item.when
        elif item.kind in ("correction_replace", "correction_delete"):
            target = item.old_when or item.when
            note = self._learned_note(target)
            if note is None:
                return self.t["not_found"].format(when=target)
            item.backup = {"old": {"title": note.title, "text": note.text}}
            if item.kind == "correction_delete":
                await vault.async_forget_learned(note.title)
            else:
                await vault.client.async_update_note(vault.vault_id, note.id, item.when, item.then)
                item.backup["when"] = item.when
        elif item.kind == "instruction":
            title = self.t["instruction_note"]
            notes = await vault.client.async_list_notes(vault.vault_id, vault.instructions_folder)
            note = next((n for n in notes if n.get("title") == title), None)
            if note is None:
                created = await vault.client.async_create_note(
                    vault.vault_id, vault.instructions_folder, title, f"- {item.text}\n"
                )
                item.backup = {"note_id": (created or {}).get("id"), "line": f"- {item.text}"}
            else:
                text = await vault.client.async_get_note_text(vault.vault_id, note["id"])
                await vault.client.async_update_note(
                    vault.vault_id, note["id"], title, f"{text.rstrip()}\n- {item.text}\n"
                )
                item.backup = {"note_id": note["id"], "line": f"- {item.text}"}
        await vault._async_write_done()
        return None

    async def async_undo(self, item: Suggestion) -> str | None:
        """Undo an applied suggestion; return why it failed, or None."""
        vault = self.vault
        await vault.async_refresh()
        old = item.backup.get("old")
        if item.kind == "instruction":
            note_id = item.backup.get("note_id")
            if note_id:
                text = await vault.client.async_get_note_text(vault.vault_id, note_id)
                lines = [line for line in text.splitlines() if line.strip() != item.backup.get("line")]
                await vault.client.async_update_note(
                    vault.vault_id, note_id, self.t["instruction_note"], "\n".join(lines) + "\n"
                )
        elif item.kind == "correction_delete":
            if old:
                await vault.client.async_create_note(
                    vault.vault_id, vault.learned_folder, old["title"], old["text"]
                )
        else:
            current = self._learned_note(item.backup.get("when", item.when))
            if old and current:
                await vault.client.async_update_note(vault.vault_id, current.id, old["title"], old["text"])
            elif current:
                await vault.client.async_delete_note(vault.vault_id, current.id)
        await vault._async_write_done()
        return None

    async def async_auto_apply(self, items: list[Suggestion]) -> None:
        """Apply the corrections the reviewer is sure about, at most MAX_AUTO."""
        applied = 0
        for item in items:
            if applied >= MAX_AUTO or not item.sure or item.kind not in CORRECTION_KINDS:
                continue
            try:
                reason = await self.async_apply(item)
            except BasaltError as err:
                reason = str(err)
            if reason is None:
                item.state = "auto"
                applied += 1
            else:
                item.sure = False  # could not be applied: ask instead
                _LOGGER.info("Suggestion not applied automatically: %s", reason)

    # ---- rendering ----

    def _describe(self, item: Suggestion) -> str:
        kind = self.t["kinds"][item.kind]
        if item.kind == "correction_new":
            body = f"„{item.when}“: {item.then}"
        elif item.kind == "correction_replace":
            body = f"„{item.old_when or item.when}“ → „{item.when}“: {item.then}"
        elif item.kind == "correction_delete":
            body = f"„{item.old_when or item.when}“"
        else:
            body = item.text
        unsure = f" ({self.t['unsure']})" if item.kind in CORRECTION_KINDS and item.state == "open" else ""
        why = f"\n   {self.t['why']}: {item.why}" if item.why else ""
        outside = f" {self.t['outside']}" if item.kind not in VAULT_KINDS else ""
        return f"**{kind}**{unsure}: {body}{why}{outside}"

    def render(self, ids: dict[str, Suggestion]) -> str:
        """Render the sections with checkboxes; ids are A1… for applied and V1… for waiting suggestions."""
        auto = [(key, item) for key, item in ids.items() if key.startswith("A")]
        waiting = [(key, item) for key, item in ids.items() if key.startswith("V")]
        none = "Nichts." if self.t is TEXTS["de"] else "Nothing."
        lines = [self.t["auto"], ""]
        for key, item in auto:
            lines += [f"1. {self._describe(item)}", f"   - [ ] {self.t['undo']} ({key})"]
        if not auto:
            lines.append(none)
        lines += ["", self.t["waiting"], ""]
        for key, item in waiting:
            box = self.t["apply"] if item.kind in VAULT_KINDS else self.t["done"]
            lines += [f"1. {self._describe(item)}", f"   - [ ] {box} ({key})"]
        if not waiting:
            lines.append(none)
        return "\n".join(lines)

    # ---- ticked boxes ----

    async def async_process(self) -> int:
        """Act on ticked boxes in the stored reports; return how many were handled."""
        handled = 0
        for note_id, report in list(self.store.reports.items()):
            items = {key: Suggestion(**data) for key, data in report.get("items", {}).items()}
            if not any(item.state in ("open", "auto") for item in items.values()):
                continue
            try:
                body = await self.vault.client.async_get_note_raw(self.vault.vault_id, note_id)
            except BasaltError as err:
                _LOGGER.debug("Report %s not readable: %s", note_id, err)
                continue
            changed = False
            date = dt_util.now().strftime("%d.%m.")
            for key in CHECKED.findall(body):
                item = items.get(key)
                if item is None:
                    continue
                result = None
                if key.startswith("A") and item.state == "auto":
                    reason = await self.async_undo(item)
                    item.state = "undone" if reason is None else item.state
                    result = self.t["undone"] if reason is None else self.t["failed"].format(reason=reason)
                elif key.startswith("V") and item.state == "open":
                    if item.kind in VAULT_KINDS:
                        reason = await self.async_apply(item)
                        item.state = "applied" if reason is None else "failed"
                        result = (
                            self.t["applied"] if reason is None else self.t["failed"].format(reason=reason)
                        )
                    else:
                        item.state = "done"
                        result = self.t["marked"]
                if result is None:
                    continue
                body = re.sub(
                    rf"^(\s*[-*] \[[xX]\] )[^\n]*\({key}\)\s*$",
                    lambda m, r=result, k=key, d=date: f"{m.group(1)}{r.format(date=d)} ({k})",
                    body,
                    flags=re.MULTILINE,
                )
                handled += 1
                changed = True
            if changed:
                report["items"] = {key: item.__dict__ for key, item in items.items()}
                await self.vault.client.async_update_note(self.vault.vault_id, note_id, report["title"], body)
                await self.store.async_save()
        return handled
