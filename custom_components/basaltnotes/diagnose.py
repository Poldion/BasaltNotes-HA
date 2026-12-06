"""Diagnosis tools: what happened to a device (fast), and a thorough read-only analysis (slow, in the background).

what_happened reads the logbook of the devices the user names and says who or what changed them. deep_analysis hands
a question to the reviewer model (thinking, no persona) together with the logbook and the configuration of the
automations involved, including a check for blueprint inputs the blueprint does not know. Nothing is changed. The
result is stored as a note in the folder Analyses/Analysen, announced on the satellite that heard the question, and
reported with the event basaltnotes_analysis_done.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .embeddings import Embedder, EmbeddingError, cosine
from .learning import async_house_description
from .modelio import async_ask_json, async_create_note_retry, text_field
from .vault import _words

if TYPE_CHECKING:
    from .vault import AssistVault

_LOGGER = logging.getLogger(__name__)

EVENT_ANALYSIS_DONE = "basaltnotes_analysis_done"
MAX_ENTITIES = 5
MAX_EVENTS = 40
ANALYSIS_HOURS = 48
MAX_CONFIG = 6000
MAX_MEANING = 400
MAX_RELATED = 4
MAX_ROUTINE_TEXT = 400
EMBED_BATCH = 64
# as for notes in vault.py: fitting texts mostly score 0.38–0.70 with EmbeddingGemma, unrelated ones below 0.30
MEANING_MIN = 0.36
MEANING_SPREAD = 0.12
MAX_CONFIGS = 8
ANALYSIS_TIMEOUT = 600
MAX_TITLE = 60
CONVERSATION_HOURS = 6
MAX_CONVERSATION_TURNS = 12

TEXTS = {
    "de": {
        "folder": "Analysen",
        "title": "Analyse {date}: {question}",
        "started": "Ich denke darüber nach. Das dauert ein paar Minuten, höchstens zehn; das Ergebnis sage ich hier an und lege es "
        "als Notiz ab.",
        "not_set_up": "Für gründliche Analysen ist kein Prüfer-Modell eingerichtet.",
        "busy": "Ich denke schon über eine andere Frage nach.",
        "no_match": "Kein Gerät mit diesem Namen gefunden.",
        "by_user": "von Hand (Person)",
        "by": "durch",
        "instructions": """Du bist ein neutraler Prüfer für ein Smart Home (Home Assistant). Der Nutzer hat gefragt:
„{question}“

Finde anhand der Daten unten heraus, was passiert ist und warum. Prüfe besonders die Konfiguration der beteiligten \\
Automationen: Bedingungen, Auslöser, Bypass- und Zeitfenster-Einstellungen, und Eingaben, die der Blueprint nicht \\
kennt (die wirken nicht). Richte dich nach der Bedeutung der Eingaben laut Blueprint, nicht nur nach ihrem Namen. \
Die Konfiguration ist die aktuelle; ältere Ereignisse im Logbuch können noch von einer früheren Konfiguration \
stammen, achte auf das Datum. „Gerade eben“ oder „die letzten“ meint die Zeit kurz vor jetzt; alte Ereignisse \
erklären keine neuen. Bei Fragen zum Sprachassistenten selbst (keine oder falsche Antwort) sind die letzten \
Gespräche die wichtigste Quelle: Eine leere Antwort nach einem Werkzeugaufruf heißt, das Sprachmodell hat nach dem \
Werkzeugergebnis ohne Text aufgehört. Hört ein Satellit zu (listening) und geht ohne processing wieder auf idle, \
wurde keine Sprache erkannt; dann gibt es auch kein Gespräch. Du darfst nichts ändern, nur erklären. Erfinde \
nichts; reichen die Daten nicht, sag das.

Antworte ausschließlich mit einem JSON-Objekt ohne Text davor oder danach. In allen Texten keine geraden doppelten Anführungszeichen ("), für Zitate nur „…“ oder '…'. Format:
{"title": "Titel der Notiz: worum es geht, höchstens sechs Wörter, ohne Datum",
  "short": "zwei bis drei kurze Sätze zum Vorlesen: Ursache und was zu tun wäre, ohne Sonderzeichen",
  "analysis": "die Begründung in Markdown, mit Uhrzeiten und Namen aus den Daten",
  "suggestion": "was konkret zu ändern wäre (Automation, Einstellung, Gerät), oder leer"}

DATEN:
{material}""",
        "logbook": "Logbuch der letzten {hours} Stunden für {name} ({entity_id}):",
        "now": "Jetzt ist {now}.",
        "conversations": "Letzte Gespräche mit dem Sprachassistenten (höchstens {hours} Stunden, neueste zuletzt; "
        "Frage → Werkzeuge → Antwort):",
        "no_reply": "KEINE ANTWORT (leer)",
        "tool_error": "Fehler",
        "ago": "vor {minutes} min",
        "automations": "Automationen und Skripte, die zur Frage passen, diese Geräte nutzen oder geschaltet haben "
        "(Konfiguration, nur lesend):",
        "index": "Keine passende Automation gefunden. Alle Automationen und Skripte (nur Namen):",
        "unknown_inputs": "Achtung: Eingaben, die der Blueprint {path} nicht kennt und die deshalb nicht wirken: "
        "{inputs}",
        "input_meanings": "Bedeutung der verwendeten Eingaben laut Blueprint {path}:",
        "analysis_h": "## Analyse",
        "suggestion_h": "## Vorschlag",
        "basis_h": "## Grundlage",
        "no_answer": "Ich konnte die Frage nicht klären.",
        "timeout": "Ich habe zehn Minuten nachgedacht und bin zu keinem Ergebnis gekommen.",
        "what_tool": "Schnell nachsehen, was mit einem Gerät passiert ist und wer oder was es geschaltet hat "
        "(Logbuch). Für Fragen wie „Warum ist das Licht angegangen?“ oder „Wann ging die Tür auf?“. Erzähle danach, "
        "was passiert ist, mit Uhrzeiten und Auslöser.",
        "what_name": "Name des Geräts, wie der Nutzer es nennt",
        "what_hours": "Wie viele Stunden zurück (Standard 24, höchstens 168)",
        "deep_tool": "Gründliche Analyse mit Nachdenken, dauert einige Minuten (höchstens zehn) und läuft im Hintergrund. Nur "
        "aufrufen, wenn der Nutzer ausdrücklich „denk (mal) darüber nach“, „analysier“ oder „finde heraus“ sagt. Sag "
        "danach nur, dass du nachdenkst; das Ergebnis wird später angesagt.",
        "deep_question": "Die Frage des Nutzers in eigenen Worten, vollständig",
        "deep_names": "Namen der betroffenen Geräte, falls genannt",
    },
    "en": {
        "folder": "Analyses",
        "title": "Analysis {date}: {question}",
        "started": "I am thinking about it. That takes a few minutes, at most ten; I will announce the result here and "
        "store it as a note.",
        "not_set_up": "No reviewer model is set up for thorough analyses.",
        "busy": "I am already thinking about another question.",
        "no_match": "No device with this name found.",
        "by_user": "by hand (person)",
        "by": "by",
        "instructions": """You are a neutral reviewer for a smart home (Home Assistant). The user asked:
"{question}"

Use the data below to find out what happened and why. Check in particular the configuration of the automations \\
involved: conditions, triggers, bypass and time window settings, and inputs the blueprint does not know (they have \\
no effect). Go by the meaning of the inputs according to the blueprint, not only by their names. The \
configuration is the current one; older logbook events may stem from an earlier configuration, mind the dates. \
"Just now" or "the last ones" means shortly before now; old events do not explain new ones. For questions about \
the voice assistant itself (no answer or a wrong one) the recent conversations are the main source: an empty answer \
after a tool call means the language model stopped without text after the tool result. If a satellite listens \
(listening) and goes back to idle without processing, no speech was recognised, so there is no conversation either. \
You must not change anything, only explain. Do not invent anything; if the data is not enough, say so.

Answer only with a JSON object without text before or after it. Inside all texts use no straight double quotes ("); quote with '…' or “…” only. Format:
{"title": "title of the note: what it is about, at most six words, without a date",
  "short": "two or three short sentences to be read aloud: the cause and what to do, without special characters",
  "analysis": "the reasoning in Markdown, with times and names from the data",
  "suggestion": "what exactly to change (automation, setting, device), or empty"}

DATA:
{material}""",
        "logbook": "Logbook of the last {hours} hours for {name} ({entity_id}):",
        "now": "It is now {now}.",
        "conversations": "Recent conversations with the voice assistant (at most {hours} hours, newest last; "
        "question → tools → answer):",
        "no_reply": "NO ANSWER (empty)",
        "tool_error": "error",
        "ago": "{minutes} min ago",
        "automations": "Automations and scripts that fit the question, use or switched these devices (configuration, "
        "read only):",
        "index": "No fitting automation found. All automations and scripts (names only):",
        "unknown_inputs": "Attention: inputs the blueprint {path} does not know, so they have no effect: {inputs}",
        "input_meanings": "Meaning of the inputs in use according to the blueprint {path}:",
        "analysis_h": "## Analysis",
        "suggestion_h": "## Suggestion",
        "basis_h": "## Basis",
        "no_answer": "I could not answer the question.",
        "timeout": "I thought about it for ten minutes and came to no result.",
        "what_tool": "Quickly look up what happened to a device and who or what switched it (logbook). For "
        'questions like "Why did the light turn on?" or "When did the door open?". Then tell what happened, with '
        "times and cause.",
        "what_name": "Name of the device as the user calls it",
        "what_hours": "How many hours back (default 24, at most 168)",
        "deep_tool": "Thorough analysis with thinking; takes several minutes (at most ten) and runs in the background. Only "
        'call it when the user explicitly says "think about it", "analyse" or "find out". Afterwards only say '
        "that you are thinking; the result is announced later.",
        "deep_question": "The user's question in your own words, complete",
        "deep_names": "Names of the devices concerned, if given",
    },
}


def texts_for(language: str) -> dict[str, str]:
    """Return the texts for a Home Assistant language."""
    return TEXTS["de"] if language.lower().startswith("de") else TEXTS["en"]


def _norm(text: str) -> str:
    return " ".join(str(text or "").casefold().replace("-", " ").split())


def find_entities(hass: HomeAssistant, name: str, area_id: str | None = None) -> list[str]:
    """Return the exposed entities whose name or alias fits, best first; the area of the satellite breaks ties."""
    wanted = _norm(name)
    if not wanted:
        return []
    registry = er.async_get(hass)
    scored: list[tuple[int, str]] = []
    for state in hass.states.async_all():
        if not async_should_expose(hass, "conversation", state.entity_id):
            continue
        entry = registry.async_get(state.entity_id)
        names = {_norm(state.attributes.get("friendly_name", "")), _norm(state.object_id.replace("_", " "))}
        if entry:
            names |= {_norm(alias) for alias in entry.aliases if isinstance(alias, str)}
        names.discard("")
        if wanted in names:
            score = 3
        elif any(wanted in n or n in wanted for n in names):
            score = 2
        else:
            continue
        if area_id and entry and entry.area_id == area_id:
            score += 1
        scored.append((score, state.entity_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    best = scored[0][0] if scored else 0
    return [entity_id for score, entity_id in scored if score == best][:MAX_ENTITIES]


async def async_logbook(hass: HomeAssistant, entity_ids: list[str], hours: int) -> list[dict[str, Any]]:
    """Return the logbook entries of the entities, with what caused them (context)."""
    from homeassistant.components.logbook.helpers import async_determine_event_types
    from homeassistant.components.logbook.processor import EventProcessor
    from homeassistant.components.recorder import get_instance

    end = dt_util.utcnow()
    start = end - timedelta(hours=hours)
    event_types = async_determine_event_types(hass, entity_ids, None)
    processor = EventProcessor(
        hass, event_types, entity_ids, None, None, timestamp=False, include_entity_name=True
    )
    return await get_instance(hass).async_add_executor_job(processor.get_events, start, end)


def describe(entry: dict[str, Any], t: dict[str, str]) -> str:
    """Return one logbook entry as a short line: time, what, and who or what caused it."""
    when = dt_util.parse_datetime(str(entry.get("when"))) if entry.get("when") else None
    time = dt_util.as_local(when).strftime("%d.%m. %H:%M:%S") if when else "?"
    what = entry.get("state") or entry.get("message") or ""
    cause = entry.get("context_name") or entry.get("context_entity_id_name") or entry.get("context_entity_id")
    if cause and entry.get("context_message"):
        cause = f"{cause} ({entry['context_message']})"
    elif not cause and entry.get("context_user_id"):
        cause = t["by_user"]
    elif not cause:
        cause = entry.get("context_event_type") or ""
    return f"{time} {entry.get('name') or entry.get('entity_id')}: {what}" + (
        f" – {t['by']} {cause}" if cause else ""
    )


async def async_what_happened(
    hass: HomeAssistant, name: str, hours: int, area_id: str | None
) -> dict[str, Any]:
    """Fast answer for "why did …": the logbook lines of the matching devices."""
    t = texts_for(hass.config.language)
    entity_ids = find_entities(hass, name, area_id)
    if not entity_ids:
        return {"error": t["no_match"]}
    entries = await async_logbook(hass, entity_ids, hours)
    lines = [describe(entry, t) for entry in entries][-MAX_EVENTS:]
    return {"devices": entity_ids, "hours": hours, "events": lines, "count": len(entries)}


def find_related(hass: HomeAssistant, question: str) -> list[str]:
    """Return automations and scripts whose name or description fits the words of the question, best first."""
    words = {w for w in _words(question) if len(w) >= 4}
    if not words:
        return []
    scored: list[tuple[int, str]] = []
    for state in hass.states.async_all(("automation", "script")):
        entity = _component_entity(hass, state.entity_id)
        config = getattr(entity, "raw_config", None) or {}
        text = _norm(
            f"{state.attributes.get('friendly_name', '')} {state.object_id.replace('_', ' ')} "
            f"{config.get('description', '') if isinstance(config, dict) else ''}"
        )
        found = _words(text)
        # by a shared stem, so "Weckers" finds "Wecker stellen"
        hits = sum(
            1 for word in words if any(f.startswith(word[:5]) or word.startswith(f[:5]) for f in found)
        )
        if hits:
            scored.append((hits, state.entity_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [entity_id for _, entity_id in scored[:MAX_RELATED]]


def _routine_text(hass: HomeAssistant, state) -> str:
    """Return what an automation or script is about: its name and description."""
    entity = _component_entity(hass, state.entity_id)
    config = getattr(entity, "raw_config", None) or {}
    description = str(config.get("description") or "") if isinstance(config, dict) else ""
    return f"{state.attributes.get('friendly_name', state.entity_id)}. {description}".strip()[
        :MAX_ROUTINE_TEXT
    ]


async def async_find_related(
    hass: HomeAssistant, question: str, embedder: Embedder | None, cache: dict[str, tuple[str, list[float]]]
) -> list[str]:
    """Return automations and scripts that fit the question: by meaning (embeddings) and by words.

    The vectors of the routines are cached by their text, so only new or changed ones are embedded again.
    Without an embedding server, or if it does not answer, the words decide.
    """
    by_words = find_related(hass, question)
    if embedder is None:
        return by_words
    texts = {
        state.entity_id: _routine_text(hass, state)
        for state in hass.states.async_all(("automation", "script"))
    }
    for entity_id in [e for e in cache if e not in texts]:
        del cache[entity_id]
    missing = [entity_id for entity_id, text in texts.items() if cache.get(entity_id, ("",))[0] != text]
    try:
        for start in range(0, len(missing), EMBED_BATCH):
            batch = missing[start : start + EMBED_BATCH]
            vectors = await embedder.async_embed([texts[e] for e in batch], query=False)
            for entity_id, vector in zip(batch, vectors, strict=True):
                cache[entity_id] = (texts[entity_id], vector)
        question_vector = (await embedder.async_embed([question], query=True))[0]
    except EmbeddingError as err:
        _LOGGER.debug("Embeddings not available, words decide: %s", err)
        return by_words
    scored = sorted(
        ((cosine(question_vector, cache[e][1]), e) for e in texts if e in cache), key=lambda item: -item[0]
    )
    best = scored[0][0] if scored else 0.0
    by_meaning = [e for score, e in scored if score >= MEANING_MIN and score >= best - MEANING_SPREAD][
        :MAX_RELATED
    ]
    return list(dict.fromkeys(by_meaning + by_words))[: MAX_RELATED + 2]


def _component_entity(hass: HomeAssistant, entity_id: str):
    """Return the entity object of an automation or script, or None."""
    from homeassistant.helpers.entity_component import DATA_INSTANCES

    component = hass.data.get(DATA_INSTANCES, {}).get(entity_id.split(".", 1)[0])
    return component.get_entity(entity_id) if component else None


def _index(hass: HomeAssistant) -> list[str]:
    """Return the names of all automations and scripts, so the reviewer can at least point at candidates."""
    return sorted(
        f"- {state.entity_id}: {state.attributes.get('friendly_name', '')}"
        for state in hass.states.async_all(("automation", "script"))
    )


async def _automation_material(
    hass: HomeAssistant,
    entity_ids: list[str],
    entries: list[dict[str, Any]],
    related: list[str] | None = None,
) -> list[str]:
    """Return the configuration of the automations and scripts involved, with a check of unknown blueprint inputs."""
    from homeassistant.components.automation import automations_with_entity
    from homeassistant.components.automation.helpers import async_get_blueprints

    t = texts_for(hass.config.language)
    involved: list[str] = list(related or [])
    for entity_id in entity_ids:
        involved += automations_with_entity(hass, entity_id)
    involved += [
        e["context_entity_id"]
        for e in entries
        if str(e.get("context_entity_id", "")).startswith(("automation.", "script."))
    ]
    lines: list[str] = []
    for automation_id in list(dict.fromkeys(involved))[:MAX_CONFIGS]:
        entity = _component_entity(hass, automation_id)
        if entity is None:
            continue
        # Blueprint automations: the inputs as written (short and meaningful) instead of the expanded config
        config = (
            getattr(entity, "_blueprint_inputs", None)
            or getattr(entity, "_raw_blueprint_inputs", None)
            or getattr(entity, "raw_config", None)
            or {}
        )
        text = json.dumps(config, ensure_ascii=False, default=str)
        lines += ["", f"{automation_id}:", text[:MAX_CONFIG]]
        blueprint = config.get("use_blueprint") if isinstance(config, dict) else None
        if blueprint:
            try:
                known = (await async_get_blueprints(hass).async_get_blueprint(blueprint["path"])).inputs
            except Exception as err:  # noqa: BLE001 - the analysis goes on without the check
                _LOGGER.debug("Blueprint %s not readable: %s", blueprint.get("path"), err)
                continue
            used = blueprint.get("input") or {}
            unknown = sorted(set(used) - set(known))
            if unknown:
                lines.append(t["unknown_inputs"].format(path=blueprint["path"], inputs=", ".join(unknown)))
            # what the inputs in use mean, from the blueprint itself
            meanings = [
                f"- {key}: {_meaning(known[key])}"
                for key in used
                if key in known and isinstance(known[key], dict) and _meaning(known[key])
            ]
            if meanings:
                lines += [t["input_meanings"].format(path=blueprint["path"]), *meanings]
    return lines


def _meaning(spec: dict[str, Any]) -> str:
    """Return name and description of a blueprint input, shortened."""
    text = " – ".join(str(spec[k]).replace("\n", " ") for k in ("name", "description") if spec.get(k))
    return text[:MAX_MEANING] + ("…" if len(text) > MAX_MEANING else "")


def _satellite_of(hass: HomeAssistant, device_id: str | None) -> str | None:
    if not device_id:
        return None
    registry = er.async_get(hass)
    return next(
        (
            e.entity_id
            for e in er.async_entries_for_device(registry, device_id)
            if e.domain == "assist_satellite"
        ),
        None,
    )


def _shorten(text: str, limit: int) -> str:
    """Cut a text at the last whole word that fits and mark the cut."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0] if " " in text[: limit - 1] else text[: limit - 1]
    return cut.rstrip(" ,;:-") + "…"


def note_topic(title: Any, question: str) -> str:
    """Return what the note title says: the reviewer's short title, else the question cut at a whole word."""
    for text in (title, question):
        text = " ".join(str(text or "").replace("/", " ").replace("\\", " ").split()).strip(" .!?\"'„“")
        if text:
            return _shorten(text, MAX_TITLE)
    return "?"


# The answer form of an analysis; Home Assistant passes it to the model as a JSON schema
ANALYSIS_STRUCTURE = {
    "title": text_field("title of the note: what it is about, at most six words, without a date"),
    "short": text_field("two or three short sentences to be read aloud: cause and what to do", True),
    "analysis": text_field("the reasoning in Markdown, with times and names from the data", True, True),
    "suggestion": text_field("what exactly to change, or empty", False, True),
}


def conversation_lines(log: Any, t: dict[str, str], now: datetime) -> list[str]:
    """Return the recent turns of the conversation log as short lines, oldest first."""
    if log is None:
        return []
    turns = log.since(now - timedelta(hours=CONVERSATION_HOURS))[-MAX_CONVERSATION_TURNS:]
    lines = []
    for turn in turns:
        tools = ", ".join(
            tool.get("name", "") + (f" ({t['tool_error']}: {tool['error']})" if tool.get("error") else "")
            for tool in turn.tools
        )
        started = dt_util.as_local(turn.started_at)
        minutes = max(0, round((now - turn.started_at).total_seconds() / 60))
        answer = f"„{turn.answer}“" if turn.answer else t["no_reply"]
        lines.append(
            f"- {started.strftime('%d.%m. %H:%M:%S')} ({t['ago'].format(minutes=minutes)}): „{turn.question}“ → "
            f"[{tools or '-'}] → {answer} ({turn.seconds} s)"
        )
    return lines


class Analyst:
    """Runs one thorough analysis at a time in the background."""

    def __init__(
        self, hass: HomeAssistant, vault: AssistVault, review_entity: str | None, web_url: str
    ) -> None:
        """Initialize."""
        self.hass = hass
        self.vault = vault
        self.review_entity = review_entity
        self.web_url = web_url
        self.running = False
        # the conversation log, if conversations are logged (set by __init__)
        self.log: Any = None
        # entity id -> (text, vector) of the automations and scripts, for matching by meaning
        self._vectors: dict[str, tuple[str, list[float]]] = {}

    def start(
        self, question: str, names: list[str], device_id: str | None, area_id: str | None
    ) -> dict[str, Any]:
        """Start the analysis and return at once what the assistant should say."""
        t = texts_for(self.hass.config.language)
        if not self.review_entity:
            return {"started": False, "say": t["not_set_up"]}
        if self.running:
            return {"started": False, "say": t["busy"]}
        self.running = True
        self.hass.async_create_background_task(
            self._async_run(question, names, device_id, area_id), "basaltnotes_deep_analysis"
        )
        return {"started": True, "say": t["started"]}

    async def _async_run(
        self, question: str, names: list[str], device_id: str | None, area_id: str | None
    ) -> None:
        try:
            await self.async_analyse(question, names, device_id, area_id)
        except Exception:
            _LOGGER.exception("The analysis failed")
        finally:
            self.running = False

    async def async_analyse(
        self, question: str, names: list[str], device_id: str | None, area_id: str | None
    ) -> str:
        """Collect the material, ask the reviewer, store, announce and report the result; return the note title."""
        hass, t = self.hass, texts_for(self.hass.config.language)
        entity_ids: list[str] = []
        for name in names or [question]:
            entity_ids += find_entities(hass, name, area_id)
        entity_ids = list(dict.fromkeys(entity_ids))[:MAX_ENTITIES]
        # Questions about a routine ("Gute Nacht", "Wecker") name automations and scripts rather than devices
        related = await async_find_related(hass, question, self.vault.embedder, self._vectors)
        now = dt_util.now()
        lines: list[str] = [t["now"].format(now=now.strftime("%d.%m.%Y %H:%M"))]
        if talk := conversation_lines(self.log, t, dt_util.utcnow()):
            lines += ["", t["conversations"].format(hours=CONVERSATION_HOURS), *talk]
        all_entries: list[dict[str, Any]] = []
        for entity_id in entity_ids + related:
            entries = await async_logbook(hass, [entity_id], ANALYSIS_HOURS)
            all_entries += entries
            state = hass.states.get(entity_id)
            name = state.attributes.get("friendly_name", entity_id) if state else entity_id
            lines += ["", t["logbook"].format(hours=ANALYSIS_HOURS, name=name, entity_id=entity_id)]
            lines += [f"- {describe(e, t)}" for e in entries][-MAX_EVENTS:]
        automations = await _automation_material(hass, entity_ids, all_entries, related)
        if automations:
            lines += ["", t["automations"], *automations]
        else:
            lines += ["", t["index"], *_index(hass)]
        material = "\n".join(lines).strip() or "-"
        if house := await async_house_description(self.vault, hass.config.language):
            material = f"{house}\n\n{material}"
        try:
            # A model caught in a loop must not run for ever; cancelling closes the request, so it stops
            async with asyncio.timeout(ANALYSIS_TIMEOUT):
                data, raw = await async_ask_json(
                    hass,
                    self.review_entity,
                    "basaltnotes_deep_analysis",
                    t["instructions"].replace("{question}", question).replace("{material}", material),
                    ANALYSIS_STRUCTURE,
                )
        except TimeoutError:
            _LOGGER.warning("The analysis took longer than %s s and was stopped", ANALYSIS_TIMEOUT)
            data, raw = {"short": t["timeout"], "analysis": t["timeout"], "suggestion": ""}, ""
        data = data or {"short": "", "analysis": raw, "suggestion": ""}
        short = str(data.get("short") or "").strip() or t["no_answer"]
        now = dt_util.now()
        title = t["title"].format(
            date=now.strftime("%Y-%m-%d %H:%M"), question=note_topic(data.get("title"), question)
        )
        body = "\n".join(
            [
                f"> {question}",
                "",
                short,
                "",
                t["analysis_h"],
                "",
                str(data.get("analysis") or "-"),
                "",
                t["suggestion_h"],
                "",
                str(data.get("suggestion") or "-"),
                "",
                t["basis_h"],
                "",
                "```",
                material,
                "```",
            ]
        )
        note = await async_create_note_retry(self.vault.client, self.vault.vault_id, t["folder"], title, body)
        note_id = (note or {}).get("id", "")
        url = (
            f"{self.web_url.rstrip('/')}/{self.vault.vault_id}/note/{note_id}"
            if self.web_url and note_id
            else ""
        )
        if satellite := _satellite_of(hass, device_id):
            await hass.services.async_call(
                "assist_satellite",
                "announce",
                {"entity_id": satellite, "message": short, "preannounce": False},
                blocking=False,
            )
        hass.bus.async_fire(
            EVENT_ANALYSIS_DONE, {"title": title, "summary": short, "url": url, "note_id": note_id}
        )
        return title
