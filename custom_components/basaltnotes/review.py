"""The weekly report: a neutral model looks at the conversation log and suggests improvements.

The report is written by an AI Task entity chosen in the options (ideally the same local model with thinking on and
without the assistant's persona). Corrections the reviewer is sure about are applied (see learning.py), everything
else waits for a ticked checkbox. The report is stored as a note in the vault's report folder.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timedelta
import logging
import re
import statistics
from typing import TYPE_CHECKING

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .api import BasaltError
from .learning import TEXTS as LEARNING_TEXTS, Learner, ReportStore, Suggestion, async_house_description
from .modelio import async_ask_json, async_create_note_retry, text_field

if TYPE_CHECKING:
    from .conversation_log import ConversationLog, Turn
    from .vault import AssistVault

_LOGGER = logging.getLogger(__name__)

REPORT_DAYS = 7
REPORT_TIMEOUT = 900
EVENT_REPORT_CREATED = "basaltnotes_report_created"
SLOW_SECONDS = 8
UNUSED_DAYS = 30
UNAVAILABLE_DAYS = 7
MAX_EXAMPLES = 15
SAMPLE = 25
# A question that starts like this most likely corrects the answer before it.
CORRECTION = re.compile(
    r"^\W*(nein|ne\b|nee\b|falsch|das war falsch|das stimmt nicht|stimmt nicht|nicht das|ich meinte|ich meine|"
    r"warum nicht gleich|quatsch|no\b|wrong|that'?s wrong|i meant)",
    re.IGNORECASE,
)

TEXTS = {
    "de": {
        "folder": "Berichte",
        "title": "Wochenbericht {year}-KW{week:02d}",
        "instructions": """Du bist ein neutraler Prüfer. Du bewertest, wie gut ein Sprachassistent in einem Smart Home \
(Home Assistant) in den letzten sieben Tagen gearbeitet hat, und schlägst konkrete Verbesserungen vor. Der Assistent \
spielt eine Persönlichkeit; ihr Ton ist gewollt und kein Fehler. Grundlage sind nur die Daten unten. Erfinde nichts. \
Reichen die Daten für eine Aussage nicht, sag das.

Prüfe besonders: Fehler von Werkzeugen und erfundene Werkzeugnamen, leere oder ausweichende Antworten, Antworten, \
die einander oder den Werkzeugergebnissen widersprechen (zum Beispiel eine Tür einmal offen, einmal zu), Antworten \
ohne nötigen Werkzeugaufruf. Achte auch aufs Lernen: Wo hat der Nutzer korrigiert oder war unzufrieden, ohne dass \
eine passende Korrektur gespeichert wurde? Sind gespeicherte Korrekturen doppelt, widersprüchlich, zu speziell oder \
überholt?

Antworte ausschließlich mit einem JSON-Objekt, ohne Text davor oder danach, mit diesen Feldern. In allen Texten keine geraden doppelten Anführungszeichen ("), für Zitate nur „…“ oder '…'. Felder:
{
  "summary": "Zwei bis vier Sätze: wie lief die Woche, was ist das wichtigste Problem",
  "problems": [{"what": "was passiert ist", "example": "Frage, was der Assistent tat, was falsch war",
                "cause": "vermutete Ursache"}],
  "suggestions": [{"kind": "eine der Arten unten", "sure": true,
                   "when": "nur bei Korrekturen: die Situation als Nebensatz mit Wenn …",
                   "then": "nur bei Korrekturen: was der Assistent dann tut, mit genauen Werkzeug- oder Gerätenamen",
                   "old_when": "bei correction_replace und correction_delete: die Situation der vorhandenen \
Korrektur, wörtlich aus der Liste",
                   "text": "bei allen anderen Arten: der fertige Satz bzw. was konkret zu tun ist",
                   "why": "Bezug auf die Daten, mit Beispiel"}],
  "cleanup": ["ungenutzte Skripte oder dauerhaft nicht verfügbare Geräte, je ein Satz"]
}

Arten: correction_new (neue Regel für eine bestimmte Situation), correction_replace (vorhandene Korrektur \
verbessern oder doppelte zusammenfassen), correction_delete (falsche, überholte oder doppelte Korrektur entfernen), \
instruction (Regel für alle Gespräche), exposure (Gerät oder Skript für den Assistenten freigeben oder entfernen), \
automation (Skript oder Automation in Home Assistant ändern), device (Hardware oder Sensor liefert falsche Werte).
Setze "sure" nur auf true, wenn die Daten den Vorschlag eindeutig belegen und er nichts verschlechtern kann; im \
Zweifel false. Höchstens acht Vorschläge, das Wichtigste zuerst. Gibt es nichts, nimm leere Listen.

DATEN:
{material}""",
        "head": "Erstellt am {date} von {entity}. Zeitraum: {start} bis {end}, {count} Anfragen.",
        "basis": "## Grundlage",
        "summary_h": "## Kurzfassung",
        "problems_h": "## Probleme",
        "cleanup_h": "## Aufräumen",
        "cause": "Ursache",
        "example": "Beispiel",
        "learning": "Korrekturen durch dich: {now} in dieser Woche, {before} in der Woche davor.",
        "counts": "{auto} selbst übernommen, {waiting} warten auf dich.",
        "unparsed": "*Der Prüfer hat kein lesbares JSON geliefert; hier sein Text ohne Kästchen.*",
        "period": "Zeitraum: {start} bis {end}",
        "count": "Anfragen: {count}, Dauer bis zur Antwort im Median {median} s, höchstens {max} s",
        "tools": "Werkzeugaufrufe (Anzahl, davon Fehler):",
        "failed": "Fehlgeschlagene Werkzeugaufrufe:",
        "empty": "Anfragen ohne Antwort:",
        "corrections": "Vermutliche Korrekturen durch den Nutzer (vorige Anfrage, dann die Korrektur):",
        "slow": f"Langsame Anfragen (über {SLOW_SECONDS} s):",
        "sample": "Stichprobe der letzten Anfragen:",
        "unused": f"Für Assist freigegebene Skripte, seit {UNUSED_DAYS} Tagen nicht ausgeführt:",
        "unavailable": f"Für Assist freigegebene Geräte, seit über {UNAVAILABLE_DAYS} Tagen nicht verfügbar:",
        "instructions_list": "Handgeschriebene Anweisungen (gelten immer, nicht doppelt vorschlagen):",
        "learned": "Gelernte Korrekturen (Situation: was dann zu tun ist):",
        "facts": "Gemerkte Fakten: {count}",
        "none": "keine",
        "no_text": "*Der Prüfer hat keinen Text geliefert. Mögliche Ursache: Die Antwortlänge ist begrenzt und das Nachdenken hat sie aufgebraucht.*",
        "never": "nie",
    },
    "en": {
        "folder": "Reports",
        "title": "Weekly report {year}-W{week:02d}",
        "instructions": """You are a neutral reviewer. You assess how well a voice assistant in a smart home (Home Assistant) worked \
during the last seven days and suggest concrete improvements. The assistant plays a persona; its tone is intended \
and not a fault. Use only the data below. Do not invent anything. If the data is not enough for a statement, say so.

Look in particular for: tool errors and invented tool names, empty or evasive answers, answers that contradict each \
other or the tool results (for example a door once open, once closed), answers without a needed tool call. Also look \
at learning: where did the user correct the assistant or was unhappy without a fitting correction being stored? Are \
stored corrections duplicated, contradicting, too specific or outdated?

Answer only with a JSON object, without text before or after it, with these fields. Inside all texts use no straight double quotes ("); quote with '…' or “…” only. Fields:
{
  "summary": "Two to four sentences: how the week went and the most important problem",
  "problems": [{"what": "what happened", "example": "question, what the assistant did, what was wrong",
                "cause": "likely cause"}],
  "suggestions": [{"kind": "one of the kinds below", "sure": true,
                   "when": "only for corrections: the situation as a clause starting with When …",
                   "then": "only for corrections: what the assistant does then, with exact tool or device names",
                   "old_when": "for correction_replace and correction_delete: the situation of the existing \
correction, word for word from the list",
                   "text": "for all other kinds: the finished sentence or what exactly to do",
                   "why": "reference to the data, with an example"}],
  "cleanup": ["unused scripts or permanently unavailable devices, one sentence each"]
}

Kinds: correction_new (new rule for one situation), correction_replace (improve an existing correction or merge \
duplicates), correction_delete (remove a wrong, outdated or duplicate correction), instruction (rule for all \
conversations), exposure (expose a device or script to the assistant or remove it), automation (change a script or \
automation in Home Assistant), device (hardware or sensor reports wrong values).
Set "sure" to true only if the data clearly supports the suggestion and it cannot make anything worse; if in doubt, \
false. At most eight suggestions, most important first. If there is nothing, use empty lists.

DATA:
{material}""",
        "head": "Created on {date} by {entity}. Period: {start} to {end}, {count} requests.",
        "basis": "## Basis",
        "summary_h": "## Summary",
        "problems_h": "## Problems",
        "cleanup_h": "## Clean-up",
        "cause": "Cause",
        "example": "Example",
        "learning": "Corrections by you: {now} this week, {before} the week before.",
        "counts": "{auto} applied by the reviewer, {waiting} waiting for you.",
        "unparsed": "*The reviewer did not return readable JSON; here is its text without checkboxes.*",
        "period": "Period: {start} to {end}",
        "count": "Requests: {count}, time to answer median {median} s, at most {max} s",
        "tools": "Tool calls (count, of which failed):",
        "failed": "Failed tool calls:",
        "empty": "Requests without an answer:",
        "corrections": "Likely corrections by the user (previous request, then the correction):",
        "slow": f"Slow requests (over {SLOW_SECONDS} s):",
        "sample": "Sample of the latest requests:",
        "unused": f"Scripts exposed to Assist, not run for {UNUSED_DAYS} days:",
        "unavailable": f"Devices exposed to Assist, unavailable for more than {UNAVAILABLE_DAYS} days:",
        "instructions_list": "Hand-written instructions (always apply, do not suggest them again):",
        "learned": "Learned corrections (situation: what to do then):",
        "facts": "Remembered facts: {count}",
        "none": "none",
        "no_text": "*The reviewer returned no text. A possible cause: the answer length is limited and thinking used it up.*",
        "never": "never",
    },
}


def texts_for(language: str) -> dict[str, str]:
    """Return the texts for a Home Assistant language."""
    return TEXTS["de"] if language.lower().startswith("de") else TEXTS["en"]


# The answer form of the weekly report; Home Assistant passes it to the model as a JSON schema
REPORT_STRUCTURE = {
    "summary": text_field("two to four sentences: how the week went, the main problem", True, True),
    "problems": {
        "description": "problems found in the data",
        "required": False,
        "selector": {"object": {"multiple": True, "fields": {
            "what": {"required": True, "selector": {"text": {}}},
            "example": {"required": False, "selector": {"text": {}}},
            "cause": {"required": False, "selector": {"text": {}}},
        }}},
    },
    "suggestions": {
        "description": "suggestions, most important first, at most eight",
        "required": False,
        "selector": {"object": {"multiple": True, "fields": {
            "kind": {"required": True, "selector": {"select": {"options": list(LEARNING_TEXTS["en"]["kinds"])}}},
            "sure": {"required": False, "selector": {"boolean": {}}},
            "when": {"required": False, "selector": {"text": {}}},
            "then": {"required": False, "selector": {"text": {}}},
            "old_when": {"required": False, "selector": {"text": {}}},
            "text": {"required": False, "selector": {"text": {}}},
            "why": {"required": False, "selector": {"text": {}}},
        }}},
    },
    "cleanup": {"description": "unused scripts or devices, one sentence each", "required": False,
                "selector": {"text": {"multiple": True}}},
}


def _turn_line(turn: Turn) -> str:
    tools = ", ".join(
        f"{t['name']}({t.get('args', '')})" + (f" FEHLER/ERROR: {t['error']}" if t.get("error") else "")
        for t in turn.tools
    )
    return f"- „{turn.question}“ → [{tools or '-'}] → „{turn.answer or '-'}“ ({turn.seconds} s)"


def count_corrections(turns: list[Turn]) -> int:
    """Count the turns in which the user most likely corrected the answer before."""
    seen: set[str] = set()
    count = 0
    for turn in turns:
        if turn.conversation_id in seen and CORRECTION.match(turn.question):
            count += 1
        seen.add(turn.conversation_id)
    return count


def build_material(hass: HomeAssistant, vault: AssistVault, turns: list[Turn], now: datetime) -> str:
    """Collect what the reviewer gets: statistics, examples, unused and broken parts, the corrections."""
    t = texts_for(hass.config.language)
    start = now - timedelta(days=REPORT_DAYS)
    lines = [t["period"].format(start=dt_util.as_local(start).date(), end=dt_util.as_local(now).date())]

    seconds = [turn.seconds for turn in turns] or [0]
    lines.append(
        t["count"].format(
            count=len(turns), median=round(statistics.median(seconds), 1), max=round(max(seconds), 1)
        )
    )

    calls: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    for turn in turns:
        for tool in turn.tools:
            calls[tool["name"]] += 1
            errors[tool["name"]] += bool(tool.get("error"))
    lines += ["", t["tools"]]
    lines += [f"- {name}: {count}, {errors[name]}" for name, count in calls.most_common()] or [
        f"- {t['none']}"
    ]

    failed = [turn for turn in turns if turn.failed_tools]
    lines += ["", t["failed"]]
    lines += [_turn_line(turn) for turn in failed[-MAX_EXAMPLES:]] or [f"- {t['none']}"]

    empty = [turn for turn in turns if not turn.answer or turn.answer == "(no response)"]
    lines += ["", t["empty"]]
    lines += [_turn_line(turn) for turn in empty[-MAX_EXAMPLES:]] or [f"- {t['none']}"]

    corrections = []
    previous: dict[str, Turn] = {}
    for turn in turns:
        before = previous.get(turn.conversation_id)
        if before and CORRECTION.match(turn.question):
            corrections.append(f"{_turn_line(before)}\n  {_turn_line(turn)}")
        previous[turn.conversation_id] = turn
    lines += ["", t["corrections"]]
    lines += corrections[-MAX_EXAMPLES:] or [f"- {t['none']}"]

    slow = sorted((turn for turn in turns if turn.seconds > SLOW_SECONDS), key=lambda x: -x.seconds)
    lines += ["", t["slow"]]
    lines += [_turn_line(turn) for turn in slow[:10]] or [f"- {t['none']}"]

    lines += ["", t["sample"]]
    lines += [_turn_line(turn) for turn in turns[-SAMPLE:]] or [f"- {t['none']}"]

    unused, unavailable = [], []
    for state in hass.states.async_all():
        if not async_should_expose(hass, "conversation", state.entity_id):
            continue
        name = state.attributes.get("friendly_name", state.entity_id)
        if state.domain == "script":
            last = dt_util.parse_datetime(str(state.attributes.get("last_triggered") or ""))
            if last is None or now - last > timedelta(days=UNUSED_DAYS):
                when = dt_util.as_local(last).date() if last else t["never"]
                unused.append(f"- {state.entity_id} ({name}), {when}")
        elif state.state == STATE_UNAVAILABLE and now - state.last_changed > timedelta(days=UNAVAILABLE_DAYS):
            unavailable.append(f"- {state.entity_id} ({name}), {dt_util.as_local(state.last_changed).date()}")
    lines += ["", t["unused"], *(unused or [f"- {t['none']}"])]
    lines += ["", t["unavailable"], *(unavailable or [f"- {t['none']}"])]

    lines += ["", t["instructions_list"]]
    lines += [n.text.strip() for n in vault.instructions if n.text.strip()] or [f"- {t['none']}"]
    lines += ["", t["learned"]]
    lines += [f"- {n.title}: {n.text}" for n in vault.learned] or [f"- {t['none']}"]
    lines += ["", t["facts"].format(count=len(vault.memories))]
    return "\n".join(lines)


def _short(text: str, limit: int = 300) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _summary(text: str, limit: int = 300) -> str:
    """Return the first section of the report (the summary), shortened for a notification."""
    lines, started = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            if started:
                break
            started = True
            continue
        if started and line.strip():
            lines.append(line.strip())
    summary = " ".join(lines) or text.strip()
    return summary if len(summary) <= limit else summary[: limit - 1] + "…"


async def async_create_report(
    hass: HomeAssistant,
    vault: AssistVault,
    log: ConversationLog,
    entity_id: str,
    web_url: str = "",
    store: ReportStore | None = None,
) -> str:
    """Write the weekly report into the vault and return its title.

    The reviewer's suggestions are applied (only corrections it is sure about) or listed with checkboxes; the
    store remembers them so ticked boxes can be acted on later. Afterwards the event basaltnotes_report_created
    carries the title, a short summary and the address of the note in the BasaltNotes web app.
    """
    t = texts_for(hass.config.language)
    now = dt_util.utcnow()
    turns = log.since(now - timedelta(days=REPORT_DAYS))
    corrections_now = count_corrections(turns)
    corrections_before = count_corrections(
        [
            x
            for x in log.since(now - timedelta(days=2 * REPORT_DAYS))
            if x.started_at < now - timedelta(days=REPORT_DAYS)
        ]
    )
    material = build_material(hass, vault, turns, now)
    if house := await async_house_description(vault, hass.config.language):
        material = f"{house}\n\n{material}"
    try:
        # A model caught in a loop must not run for ever; cancelling closes the request, so it stops
        async with asyncio.timeout(REPORT_TIMEOUT):
            data, raw = await async_ask_json(
                hass,
                entity_id,
                "basaltnotes_weekly_report",
                t["instructions"].replace("{material}", material),
                REPORT_STRUCTURE,
            )
    except TimeoutError:
        _LOGGER.warning("The weekly report took longer than %s s and was stopped", REPORT_TIMEOUT)
        data, raw = None, ""
    learner = Learner(hass, vault, store or ReportStore(hass, "unsaved"))
    items: dict[str, Suggestion] = {}
    if data is None:
        if not raw:
            _LOGGER.warning("The weekly report model %s returned no text", entity_id)
        summary = ""
        text = f"{t['unparsed']}\n\n{raw}" if raw else t["no_text"]
    else:
        suggestions = [
            s
            for s in (Suggestion.from_model(x) for x in data.get("suggestions") or [] if isinstance(x, dict))
            if s
        ]
        await learner.async_auto_apply(suggestions)
        auto = [s for s in suggestions if s.state == "auto"]
        waiting = [s for s in suggestions if s.state != "auto"]
        items = {f"A{i}": s for i, s in enumerate(auto, 1)} | {f"V{i}": s for i, s in enumerate(waiting, 1)}
        summary = str(data.get("summary") or "").strip()
        problems = [p for p in data.get("problems") or [] if isinstance(p, dict)]
        problem_lines = [
            f"- **{str(p.get('what', '')).rstrip('.')}.**"
            + (f" {t['example']}: {p['example']}" if p.get("example") else "")
            + (f" {t['cause']}: {p['cause']}" if p.get("cause") else "")
            for p in problems
        ]
        cleanup = [f"- {c}" for c in data.get("cleanup") or [] if isinstance(c, str) and c.strip()]
        none = "Nichts." if t is TEXTS["de"] else "Nothing."
        text = "\n".join(
            [
                t["summary_h"],
                "",
                summary or none,
                "",
                t["problems_h"],
                "",
                *(problem_lines or [none]),
                "",
                learner.render(items),
                "",
                t["cleanup_h"],
                "",
                *(cleanup or [none]),
            ]
        )
    local = dt_util.as_local(now)
    year, week, _ = local.isocalendar()
    title = t["title"].format(year=year, week=week)
    try:
        existing = {n.get("title") for n in await vault.client.async_list_notes(vault.vault_id, t["folder"])}
    except BasaltError:
        existing = set()
    if title in existing:
        title = f"{title} {local:%H%M}"
    head = t["head"].format(
        date=f"{local:%Y-%m-%d %H:%M}",
        entity=entity_id,
        start=dt_util.as_local(now - timedelta(days=REPORT_DAYS)).date(),
        end=local.date(),
        count=len(turns),
    )
    auto_count = sum(key.startswith("A") for key in items)
    counts = t["counts"].format(auto=auto_count, waiting=len(items) - auto_count)
    learning = t["learning"].format(now=corrections_now, before=corrections_before)
    body = f"{head} {learning}\n{counts}\n\n{text}\n\n{t['basis']}\n\n```\n{material}\n```\n"
    note = await async_create_note_retry(vault.client, vault.vault_id, t["folder"], title, body)
    note_id = (note or {}).get("id", "")
    if store is not None and note_id and items:
        store.reports[note_id] = {
            "title": title,
            "created": now.isoformat(),
            "items": {key: item.__dict__ for key, item in items.items()},
        }
        await store.async_save()
    url = f"{web_url.rstrip('/')}/{vault.vault_id}/note/{note_id}" if web_url and note_id else ""
    short = _short(summary or _summary(text))
    hass.bus.async_fire(
        EVENT_REPORT_CREATED,
        {
            "title": title,
            "summary": f"{short} {counts}".strip(),
            "url": url,
            "note_id": note_id,
            "requests": len(turns),
            "applied": auto_count,
            "waiting": len(items) - auto_count,
        },
    )
    _LOGGER.info("Weekly report %s written", title)
    return title
