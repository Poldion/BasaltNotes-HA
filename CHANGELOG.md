# Changelog

## [0.9.2] – 2026-12-06

### Fixed

- A German quote closed with a straight quote („…") ended a text in the fixed answer structure, and the model then left the rest of the report empty. The reviewer is now told not to use straight double quotes inside texts, and a structured answer with an unclosed „ is asked for again as free text, which can be repaired.

## [0.9.1] – 2026-12-06

### Fixed

- The weekly report and the thorough analysis now ask the AI Task entity for a fixed structure, which Home Assistant passes to the model as a JSON schema. The answer is valid JSON whatever model is behind the entity. If the entity or model cannot keep to the structure, the request is made again as free text.
- Free text answers are repaired before reading: German quotes closed with a straight quote („…") and straight quotes inside a text that ended it early made the whole report unreadable ("the reviewer did not return readable JSON", no checkboxes).
- If the vault cannot be reached when the report or analysis is stored (for example while BasaltNotes restarts), it is tried again twice, a minute apart, instead of losing the finished text.

## [0.9.0] – 2026-12-02

### Added

- Old analyses and weekly reports are removed from the vault once a day (4:17), so they do not pile up. Two new options: "Keep analyses (days)", default 30, and "Keep weekly reports (weeks)", default 26; 0 keeps everything. A weekly report whose suggestions still wait for a ticked box stays until they are handled. Notes go to the vault's trash, nothing else in the vault is touched.

## [0.8.2] – 2026-12-02

### Changed

- Analysis notes get a short title from the reviewer (at most six words, e.g. "Alarm shift without an answer") instead of the first 60 characters of the question, which were usually cut off in the middle of a word. Without a title from the reviewer, the question is cut at the last whole word and marked with "…". The full question stays at the top of the note.

## [0.8.1] – 2026-12-02

### Changed

- The thorough analysis now gets the current time and the recent conversations with the assistant (last 6 hours, at most 12 turns: question, tools with errors, answer, how long ago). Turns that ended without an answer are marked. Questions such as "why did you not answer just now?" can now be answered from what actually happened, instead of from older logbook events.
- The reviewer is told that "just now" means shortly before now, that an empty answer after a tool call means the model stopped after the tool result, and that a satellite that listened and went back to idle without processing heard no speech.

## [0.8.0] – 2026-12-01

### Added

- House description: the notes in the vault folder `House description` (`Hausbeschreibung` in German) are given to the reviewer for every weekly report and analysis, so it knows how the home works (for example that alarms ring on the satellites and automations only set them). The assistant itself does not get them, so its prompt stays short.

## [0.7.6] – 2026-12-01

### Changed

- With an embedding server set up, the thorough analysis finds the automations and scripts that fit a question by meaning (name and description), not only by shared words. Their vectors are cached and only embedded again when they change. Without the server, or if it does not answer, the words decide as before.

## [0.7.5] – 2026-12-01

### Fixed

- The thorough analysis only looked for devices named in the question, so a question about a routine ("How is the alarm set when I say good night?") reached the reviewer without any data. It now also finds automations and scripts whose name or description fits the words of the question (by word stem) and gives their configuration and logbook. If nothing fits, the reviewer gets the names of all automations and scripts.

## [0.7.4] – 2026-12-01

### Changed

- The thorough analysis may think for up to 10 minutes instead of 5.

## [0.7.3] – 2026-12-01

### Fixed

- A model caught in a loop could keep the thorough analysis (and the weekly report) running for ever. The analysis now stops after 5 minutes and says so, the weekly report after 15 minutes; stopping closes the request, so the model stops too.

## [0.7.2] – 2026-12-01

### Fixed

- The thorough analysis got the expanded configuration of blueprint automations instead of their inputs, so the blueprint check and the meaning of the inputs were missing. It now reads the blueprint inputs as written.

## [0.7.1] – 2026-12-01

### Fixed

- The thorough analysis now also gets the meaning of each blueprint input in use (name and description from the blueprint), and is told that older logbook events may stem from an earlier configuration. Before, it judged inputs by their names only and could suggest the opposite of what was needed.

## [0.7.0] – 2026-12-01

### Added

- Tool `what_happened`: the assistant looks up in the logbook what happened to a device and who or what caused it (automation, voice command, person), by default for the last 24 hours. Fast, no thinking; for questions like "Why did the light turn on?".
- Tool `deep_analysis`: when the user says "think about it", "analyse" or "find out", the question goes to the weekly report model (thinking, no persona) and runs in the background. It gets the logbook of the devices concerned, the configuration of the automations involved (read only) and a check for blueprint inputs the blueprint does not know. The result is stored as a note in `Analyses`/`Analysen`, announced on the satellite that heard the question, and reported with the event `basaltnotes_analysis_done` (title, summary, url). Nothing is changed.

### Changed

- Tools return a `ToolResult` as Home Assistant expects from 2026.11.

## [0.6.0] – 2026-11-30

### Added

- The weekly report learns: the reviewer returns its suggestions as JSON with a kind and whether it is sure. Corrections it is sure about (new, merged, replaced or deleted; at most 3 per report) are applied right away and listed under “Applied by the reviewer” with an *Undo* checkbox. Everything else is listed under “Waiting for you” with an *Apply* checkbox (corrections and instructions) or a *Done* checkbox (scripts, automations, devices, which the integration does not change). Ticked boxes are picked up at the next refresh (at most 5 minutes) and the line then says when it was applied or undone.
- Hand-written instructions are never changed automatically; an accepted instruction is added to its own note “Additions from weekly reports”.
- The report shows how often the user corrected the assistant this week and the week before.
- The reviewer also gets the hand-written instructions, so it does not suggest rules that already exist.

### Changed

- The report sections are written by the integration from the reviewer's JSON, so the format is always the same. If the reviewer returns no readable JSON, its text is kept without checkboxes.

## [0.5.1] – 2026-11-30

### Fixed

- The conversation log ended a turn at the empty message Ollama sometimes sends before tool calls, so the real answer was missing and the request was reported as unanswered.

### Changed

- The weekly report looks in particular for invented tool names, answers that contradict each other or the tool results, and answers without a needed tool call. Each suggestion now has the lines kind, text (finished instruction, or a correction as “When …: …”) and why.

## [0.5.0] – 2026-11-30

### Added

- Conversation log: what was asked, which tools ran (and whether they failed), the answer and how long it took are kept for 28 days in Home Assistant's own storage. Only conversation agents are logged. Option “Log conversations”, on by default.
- Weekly report: every Sunday at 3:00 an AI Task entity chosen in the options (ideally the same local model with thinking on and without the assistant's persona) reviews the week as a neutral reviewer and writes a report with concrete suggestions into the folder `Reports`/`Berichte` of the vault. It gets statistics, failed tool calls, answers that stayed empty, likely corrections by the user, slow requests, a sample of the latest requests, exposed scripts that were not run for 30 days, exposed devices that are unavailable for a week, and the learned corrections. Nothing is changed automatically.
- Button “Write weekly report now”.
- Event `basaltnotes_report_created` after each report with `title`, `summary` (the first section), `url` (the note in the BasaltNotes web app), `note_id` and `requests`, for example for a notification by an automation.

## [0.4.0] – 2026-11-29

### Changed

- New option “Same prompt for every question”, on by default: all corrections are always in the prompt, and facts are looked up with `recall` instead of being added for each question. Local models reuse what they computed for the previous request instead of reading the whole prompt and all tool descriptions again; with Gemma 4 on Ollama a question without matching notes took 6.5 s before and 0.5 s after. Switch it off to get the per-question selection of 0.2.0 back.

## [0.3.0] – 2026-11-12

### Added

- Optional embedding server (OpenAI-compatible, e.g. Ollama with EmbeddingGemma): corrections and facts are chosen by meaning, and `recall` searches by meaning. Without the server, or if it does not answer within 1.5 seconds, the words decide as before.
- Rooms: a note that names a room is only chosen when that room is asked about or the satellite that heard the question stands there.
- When a correction is learned whose wording an automation with a sentence trigger answers first, the tool tells the assistant, so it can tell the user.

### Changed

- A correction for the same situation in other words replaces the existing one instead of adding a second; the tool reports which one it replaced.

## [0.2.3] – 2026-11-12

### Changed

- The installation guide covers the Marketplace that is built into Home Assistant since 2026.11 and replaces HACS.

## [0.2.2] – 2026-11-12

### Fixed

- A learned situation that starts with “ich”, “du”, “jemand” or “man” (“I”, “you” …) gets the missing “Wenn”/“When” in front.

## [0.2.1] – 2026-11-12

### Fixed

- Learned corrections are written as complete sentences: the tool now describes both fields with examples, and the text is tidied before it is stored (capital first letter, full stop, no stray quotes).
- Corrections appear in the prompt as “situation: what to do” instead of repeating “When:” in front of a sentence that already starts with it.

## [0.2.0] – 2026-11-02

### Changed

- Corrections and facts are no longer all part of the prompt. They are searched for each question, and only the best matches are added, so the prompt no longer grows with the number of notes.
- The explanation of the tools in the prompt is shorter.
- The option for the prompt length now limits the matching notes per question; its default is 600 characters.

## [0.1.1] – 2026-11-02

### Fixed

- Translations no longer contain a URL, which Home Assistant's validation does not allow.
- The manifest now names its integration category.

## [0.1.0] – 2026-11-02

### Added

- Config flow that creates its own vault in BasaltNotes or uses an existing one of the same name.
- Two LLM APIs, “BasaltNotes” and “Assist + BasaltNotes”, that bring instructions, corrections and memory into the prompt.
- Tools `remember`, `recall`, `forget`, `learn_instruction` and `forget_instruction`.
- Local copy of the notes, used when the server does not answer in time.
- Sensors for the number of instructions and remembered facts.
- German and English texts.
