"""The weekly report: a neutral model looks at the conversation log and suggests improvements.

The report is written by an AI Task entity chosen in the options (ideally the same local model with thinking on and
without the assistant's persona). It only suggests; nothing is changed automatically. The report is stored as a
note in the vault's report folder, so it can be read and kept there.
"""

from __future__ import annotations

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

if TYPE_CHECKING:
    from .conversation_log import ConversationLog, Turn
    from .vault import AssistVault

_LOGGER = logging.getLogger(__name__)

REPORT_DAYS = 7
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

Schreibe auf Deutsch in Markdown mit genau diesen Abschnitten:

## Kurzfassung
Zwei bis vier Sätze: Wie lief die Woche, was ist das wichtigste Problem.

## Probleme
Je Problem: was passiert ist, ein Beispiel aus den Daten (Frage, was der Assistent tat, was falsch war) und die \
vermutete Ursache. Prüfe dabei besonders: Fehler von Werkzeugen und erfundene Werkzeugnamen, leere oder ausweichende \
Antworten, Antworten, die einander oder den Werkzeugergebnissen widersprechen (zum Beispiel eine Tür einmal offen, \
einmal zu), Antworten ohne nötigen Werkzeugaufruf und Korrekturen durch den Nutzer.

## Vorschläge
Nummeriert, höchstens acht, das Wichtigste zuerst. Jeder Vorschlag hat genau diese drei Zeilen:
- **Art:** eine von: Anweisung (Regel für alle Gespräche), Korrektur (Regel für eine bestimmte Situation), \
Assist-Freigabe (Gerät oder Skript für den Assistenten freigeben oder entfernen), Skript oder Automation (in Home \
Assistant ändern), Gerät prüfen (Hardware oder Sensor liefert falsche Werte).
- **Text:** bei Anweisung der fertige Satz für die Anweisungen; bei Korrektur „Wenn …: …“ mit genauen Werkzeug- oder \
Gerätenamen; sonst konkret, was an welchem Skript, welcher Automation oder welchem Gerät zu tun ist.
- **Warum:** der Bezug auf die Daten, mit Beispiel.

## Aufräumen
Ungenutzte Skripte und dauerhaft nicht verfügbare Geräte, die man aus Assist nehmen oder prüfen sollte, sowie \
doppelte oder widersprüchliche Korrekturen.

Gibt es in einem Abschnitt nichts, schreibe „Nichts.“

DATEN:
{material}""",
        "head": "Erstellt am {date} von {entity}. Zeitraum: {start} bis {end}, {count} Anfragen.",
        "basis": "## Grundlage",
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
        "learned": "Gelernte Korrekturen (Situation: was dann zu tun ist):",
        "facts": "Gemerkte Fakten: {count}",
        "none": "keine",
        "no_text": "*Der Prüfer hat keinen Text geliefert. Mögliche Ursache: Die Antwortlänge ist begrenzt und das Nachdenken hat sie aufgebraucht.*",
        "never": "nie",
    },
    "en": {
        "folder": "Reports",
        "title": "Weekly report {year}-W{week:02d}",
        "instructions": """You are a neutral reviewer. You assess how well a voice assistant in a smart home (Home \
Assistant) worked during the last seven days and suggest concrete improvements. The assistant plays a persona; its \
tone is intended and not a fault. Use only the data below. Do not invent anything. If the data is not enough for a \
statement, say so.

Write in English in Markdown with exactly these sections:

## Summary
Two to four sentences: how the week went and what the most important problem is.

## Problems
For each problem: what happened, an example from the data (question, what the assistant did, what was wrong) and \
the likely cause. Look in particular for: tool errors and invented tool names, empty or evasive answers, answers \
that contradict each other or the tool results (for example a door once open, once closed), answers without a \
needed tool call, and corrections by the user.

## Suggestions
Numbered, at most eight, most important first. Each suggestion has exactly these three lines:
- **Kind:** one of: instruction (rule for all conversations), correction (rule for one situation), Assist exposure \
(expose a device or script to the assistant or remove it), script or automation (change in Home Assistant), check \
device (hardware or sensor reports wrong values).
- **Text:** for an instruction the finished sentence; for a correction "When …: …" with exact tool or device names; \
otherwise concretely what to do on which script, automation or device.
- **Why:** the reference to the data, with an example.

## Clean-up
Unused scripts and permanently unavailable devices that should be removed from Assist or checked, and duplicate or \
contradicting corrections.

If a section has nothing, write "Nothing."

DATA:
{material}""",
        "head": "Created on {date} by {entity}. Period: {start} to {end}, {count} requests.",
        "basis": "## Basis",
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


def _turn_line(turn: Turn) -> str:
    tools = ", ".join(
        f"{t['name']}({t.get('args', '')})" + (f" FEHLER/ERROR: {t['error']}" if t.get("error") else "")
        for t in turn.tools
    )
    return f"- „{turn.question}“ → [{tools or '-'}] → „{turn.answer or '-'}“ ({turn.seconds} s)"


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

    lines += ["", t["learned"]]
    lines += [f"- {n.title}: {n.text}" for n in vault.learned] or [f"- {t['none']}"]
    lines += ["", t["facts"].format(count=len(vault.memories))]
    return "\n".join(lines)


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
    hass: HomeAssistant, vault: AssistVault, log: ConversationLog, entity_id: str, web_url: str = ""
) -> str:
    """Write the weekly report into the vault and return its title.

    Afterwards the event basaltnotes_report_created carries the title, a short summary and the address of the
    note in the BasaltNotes web app, for example for a notification.
    """
    t = texts_for(hass.config.language)
    now = dt_util.utcnow()
    turns = log.since(now - timedelta(days=REPORT_DAYS))
    material = build_material(hass, vault, turns, now)
    response = await hass.services.async_call(
        "ai_task",
        "generate_data",
        {
            "task_name": "basaltnotes_weekly_report",
            "entity_id": entity_id,
            "instructions": t["instructions"].format(material=material),
        },
        blocking=True,
        return_response=True,
    )
    text = str((response or {}).get("data") or "").strip()
    if not text:
        _LOGGER.warning("The weekly report model %s returned no text", entity_id)
        text = t["no_text"]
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
    body = f"{head}\n\n{text}\n\n{t['basis']}\n\n```\n{material}\n```\n"
    note = await vault.client.async_create_note(vault.vault_id, t["folder"], title, body)
    note_id = (note or {}).get("id", "")
    url = f"{web_url.rstrip('/')}/{vault.vault_id}/note/{note_id}" if web_url and note_id else ""
    hass.bus.async_fire(
        EVENT_REPORT_CREATED,
        {"title": title, "summary": _summary(text), "url": url, "note_id": note_id, "requests": len(turns)},
    )
    _LOGGER.info("Weekly report %s written", title)
    return title
