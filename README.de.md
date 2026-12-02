# BasaltNotes für Home Assistant

🇬🇧 [English](README.md) · 🇩🇪 Deutsch

> Anweisungen und Gedächtnis deines Home-Assistant-Sprachassistenten als einfache Markdown-Notizen in
> [BasaltNotes](https://github.com/Poldion/BasaltNotes).

**Lizenz:** MIT · **Sprache:** Python · **Installation:** Marketplace oder HACS (benutzerdefiniertes Repository) · **Voraussetzung:** Home
Assistant 2026.10, BasaltNotes 0.24 · **Teil von:** [Poldion Self-Hosted](https://github.com/Poldion/BasaltNotes/blob/main/README.de.md)

## Überblick

Die Integration legt bei der Einrichtung einen eigenen Vault an und verbindet ihn mit jedem Assist-Agenten, der ein
Sprachmodell nutzt (Ollama, OpenAI, Google …). Alles, was dem Assistenten gesagt wurde oder was er gelernt hat, ist eine
Notiz, die du in BasaltNotes oder Obsidian lesen und ändern kannst, mit Git-Verlauf und Papierkorb.

## Funktionen

| Bereich | Was es tut |
|---|---|
| **Eigener Vault** | Wird bei der Einrichtung automatisch angelegt; ein vorhandener Vault gleichen Namens wird unverändert genutzt |
| **Anweisungen** | Notizen direkt in `Anweisungen/` stehen immer im Systemprompt, sortiert nach Pfad, halte sie also kurz. `enabled: false` in den Eigenschaften schaltet eine Notiz ab |
| **Korrekturen** | „Das war falsch, ich meinte …“ wird als Notiz in `Anweisungen/Gelernt/` gespeichert: Titel = Wenn, Text = Dann |
| **Schneller Prompt** | Standard: Der Prompt ist bei jeder Frage gleich – alle Korrekturen stehen darin, Fakten holt der Assistent mit `recall`. Lokale Modelle (Ollama, llama.cpp) rechnen dann nur das Neue und antworten oft Sekunden schneller |
| **Kleine Prompts** | Wahlweise: Korrekturen und Fakten werden zu jeder Frage durchsucht, nur die besten Treffer kommen in den Prompt. Er wächst nicht mit der Zahl der Notizen, ändert sich aber mit jeder Frage |
| **Nach Bedeutung** | Optional: Mit einem Embedding-Modell (z. B. EmbeddingGemma auf Ollama) werden Notizen nach Bedeutung ausgewählt, „Wie spät ist es?“ findet also auch eine Korrektur zur „Uhrzeit“. Ohne den Server entscheiden die Wörter |
| **Räume** | Eine Notiz, die einen Raum nennt, kommt nur in diesem Raum zum Zug: wenn er genannt wird oder der Satellit dort steht |
| **Keine Doppelten** | Eine Korrektur zur selben Situation in anderen Worten ersetzt die alte, statt eine zweite anzulegen |
| **Satz-Automationen** | Beantwortet eine Automation mit Satz-Trigger die Formulierung, bevor der Assistent sie hört, sagt er das beim Lernen der Korrektur |
| **Gedächtnis** | Fakten sind Notizen in `Gedächtnis/`. Der Assistent sucht sie per Werkzeug; bei „Kleine Prompts“ bekommt er die passenden zusätzlich mit der Frage |
| **Wochenbericht** | Optional: Jeden Sonntag um 3 Uhr prüft ein neutrales Modell (KI-Aufgabe, am besten lokal mit Thinking und ohne die Persönlichkeit des Assistenten) die Gespräche der Woche und schreibt Verbesserungsvorschläge als Notiz in `Berichte/`. Grundlage ist ein Gesprächsprotokoll, das 28 Tage lang nur in Home Assistant liegt. Sichere Korrekturen (höchstens 3 pro Bericht) setzt er selbst um, mit Kästchen „Rückgängig“; alles andere wartet mit Kästchen „Übernehmen“ auf dich. Abgehakte Kästchen werden beim nächsten Abgleich umgesetzt. Deine handgeschriebenen Anweisungen ändert er nie selbst |
| **Warum?** | Werkzeug `what_happened`: „Warum ist das Licht angegangen?“ – der Assistent liest das Logbuch und sagt, wer oder was es geschaltet hat |
| **Denk darüber nach** | Werkzeug `deep_analysis`: Bei „denk darüber nach“, „analysier“ oder „finde heraus“ prüft das Berichtsmodell im Hintergrund Logbuch und Automationen (nur lesend) und sagt das Ergebnis an; die ganze Analyse landet in `Analysen/` |
| **Hausbeschreibung** | Notizen im Ordner `Hausbeschreibung/` erklären dem Prüfer (Wochenbericht, Analysen), wie dein Zuhause funktioniert. Der Assistent selbst bekommt sie nicht |
| **Werkzeuge** | `remember`, `recall`, `forget`, `learn_instruction`, `forget_instruction` |
| **Geschützte Regeln** | Die Werkzeuge ändern nur `Gedächtnis/` und `Anweisungen/Gelernt/`. Deine eigenen Anweisungen lassen sich nicht per Sprache ändern |
| **Offline** | Home Assistant behält eine Kopie. Antwortet der Server nicht innerhalb von 2 Sekunden, arbeitet der Assistent mit dieser Kopie |
| **Sensoren** | Anzahl der Anweisungen und gemerkten Fakten |

Die Ordner heißen so wie die Sprache deines Home Assistant beim Verbinden (Englisch: `Instructions/`,
`Instructions/Learned/`, `Memory/`).

## Schnellstart

1. In BasaltNotes: *Einstellungen → API-Tokens → neues Token* mit dem Recht, Vaults anzulegen (`create_vault`). Das Token
   sieht dann nur den Vault, den es selbst anlegt.
2. `https://github.com/Poldion/BasaltNotes-HA` als benutzerdefiniertes Repository hinzufügen, Kategorie *Integration*,
   installieren und Home Assistant neu starten:
   - **Ab Home Assistant 2026.11:** im eingebauten *Marketplace*, der HACS ersetzt. Für eigene Repositories muss dort ein
     GitHub-Konto verbunden sein.
   - **Ältere Versionen:** in HACS unter *Benutzerdefinierte Repositories*.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → BasaltNotes*: Adresse (z. B. `http://nas.local:4400`),
   Token und Name des Vaults eintragen.
4. In den Einstellungen des Gesprächsagenten unter *Home Assistant steuern* **Assist + BasaltNotes** wählen.
5. Deine Anweisungen nach `Anweisungen/` verschieben und das Anweisungsfeld des Agenten auf eine Zeile kürzen, z. B.
   „Deine Anweisungen folgen weiter unten.“ Ist das Feld leer, nimmt Home Assistant seinen allgemeinen Standardprompt.

## Die zwei APIs

| API | Wofür |
|---|---|
| **Assist + BasaltNotes** | Der Agent soll Geräte steuern. Enthält die Assist-Werkzeuge unter ihren gewohnten Namen |
| **BasaltNotes** | Der Agent braucht nur Anweisungen und Gedächtnis, oder du kombinierst APIs selbst. Bei mehreren gewählten APIs setzt Home Assistant vor alle Werkzeugnamen einen Präfix, womit kleine lokale Modelle schlechter zurechtkommen |

## Konfiguration

*Konfigurieren* an der Integration:

| Option | Standard | Bedeutung |
|---|---|---|
| Gleicher Prompt für jede Frage | an | Alle Korrekturen immer im Prompt, Fakten nur über `recall`. Aus = „Kleine Prompts“ |
| Zeichen passender Notizen je Frage | `600` | Nur ohne „Gleicher Prompt“: Obergrenze für Korrekturen und Fakten im Prompt, höchstens 5 Notizen. `0` = Fakten nur über das Suchwerkzeug |
| Gespräche protokollieren | an | Frage, Werkzeuge, Antwort und Dauer 28 Tage lang in Home Assistant, als Grundlage für den Wochenbericht |
| Modell für den Wochenbericht | – | KI-Aufgaben-Entität; leer = kein Bericht. Knopf „Wochenbericht jetzt erstellen“ zum Ausprobieren |
| Analysen behalten (Tage) | 30 | Ältere Analysen kommen einmal am Tag (4:17 Uhr) in den Papierkorb des Vaults; 0 = alle behalten |
| Wochenberichte behalten (Wochen) | 26 | Ältere Berichte kommen einmal am Tag in den Papierkorb, außer darin warten noch Vorschläge auf einen Haken; 0 = alle behalten |
| Embedding-Server | – | OpenAI-kompatible Adresse mit `/v1` am Ende, z. B. `http://nas.local:11434/v1` für Ollama. Leer = nur Wörter |
| Embedding-Modell | `embeddinggemma` | Auf Ollama mit `ollama pull embeddinggemma` installieren |
| API-Schlüssel des Embedding-Servers | – | Nur nötig, wenn der Server einen verlangt |

Änderungen im Vault gelten ab dem nächsten Gespräch, spätestens nach 60 Sekunden.

Nach jedem Wochenbericht löst die Integration das Ereignis `basaltnotes_report_created` aus (`title`, `summary` = Kurzfassung, `url` = Link zur Notiz in BasaltNotes, `note_id`, `requests`). Damit kann eine Automation zum Beispiel eine Push-Nachricht mit Link schicken.

## Sicherheit

Anweisungen sind Teil des Systemprompts: Wer im Vault schreiben darf, kann deinen Assistenten steuern. Beschränke das
Token auf diesen Vault. Gemerkte Fakten sind im Prompt als Daten gekennzeichnet, aber ein Sprachmodell hält sich nicht
zuverlässig daran; speichere keine Texte aus unsicheren Quellen als Fakten.

## Entwicklung

Voraussetzung: Python 3.14 unter Linux oder im Container (Home Assistant läuft nicht unter Windows).

```bash
pip install -r requirements_test.txt ruff
python scripts/install_ha_test_requirements.py
ruff check custom_components tests scripts
pytest -q
```

## Lizenz

Der Code steht unter der [MIT-Lizenz](LICENSE). „Obsidian“ ist eine Marke von Dynalist Inc.; dieses Projekt ist
unabhängig und nicht damit verbunden.

## Unterstützung

Rückmeldungen, Fehlerberichte und Pull Requests sind willkommen. Du kannst mir auch
[einen Kaffee spendieren](https://buymeacoffee.com/poldion).
