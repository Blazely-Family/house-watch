# House Watch

A Home Assistant integration that keeps an eye on the whole house and tells you when something deserves attention. It learns what normal looks like from the event stream, gathers evidence around anything unusual, and asks a local LLM whether it matters. Everything runs locally.

> **Proof of concept.** Shadow mode is on by default: the LLM's judgements are recorded but never delivered, and speaking is off until you turn it on.

## How it works

1. **Watches everything.** Every state change in the common device domains is observed. There is no opt-in list. Entities carrying the ignore label (default `house_watch_ignore`), every entity of a device carrying it, diagnostic and config entities, helpers derived from other entities (groups, min/max, integrals, utility meters, statistics, derivatives, times of day, thresholds, trends) and House Watch's own entities are skipped. Numeric sensors are judged by value against their normal for the hour, not on every tick.
2. **Learns normal.** For every entity it counts how often each state happens per hour of day, weekday or weekend, and whether anyone was home; how long active states usually last; and the usual value of numeric sensors. It bootstraps from the last 28 days of recorder history, then keeps learning.
3. **Gathers evidence.** For each change it looks at what happened just before on the same device or in the same area: access-control grants, locks unlocking, covers being commanded, button presses, motion and person detection.
4. **Shortlists.** A change becomes a candidate when it is rare for the time, comes from an entity added to Home Assistant in the last week, is an opening with no request and nobody nearby at night or while away, is activity while away, involves a number plate that isn't on the known list and hasn't been seen on three earlier days (repeat sightings within 15 minutes count as one visit), or is a numeric value far from normal for the hour (by at least 4 standard deviations and 20%).
5. **Judges.** Candidates arriving within 20 seconds are batched into one call to an AI Task entity (for example from the Ollama integration). The model answers in a fixed structure: ignore, log, advise or alert, a short headline, a reason, and a dedupe key. Answers that don't validate are dropped. The model can't control anything.
6. **Situation review.** Every few minutes, things that have been on, open or running longer than usual are handed to the model to spot problems no rule describes, such as heating running with a door open. Durations survive restarts, and things that have held one state for over a week without ever being seen otherwise (a fridge plug, an always-on screen) are treated as their normal state.
7. **Always tell me.** A small set of rules you configure in the UI as a deterministic floor. They fire without the LLM.

## Delivery and smart routing

| Severity | Where |
| --- | --- |
| Alert | Spoken announcement when *Speak alerts* is on, plus phone push, with escalation if nobody acknowledges |
| Advise | `sensor.house_watch_open_advisories` (list in attributes), plus phone push when away. Never spoken. |
| Log | History only |

- **Panels.** By day an alert is spoken on the speaker in the area with the latest motion (from the last 10 minutes), or on every speaker outside the *quiet areas* if there's no recent motion near one. At night it goes to every speaker outside the quiet areas (bedrooms, say). When everyone is away, nothing is spoken.
- **Phones.** When the event was caused by someone House Watch can name (an access-control actor, or the Home Assistant user who pressed the button), that person's phone is told first. Otherwise, or when away, every configured phone. Phones are matched to people through each person's mobile app trackers.
- **Acknowledge and escalate.** Alert pushes carry *Got it*, *Not useful* and *Never for this*. If nobody acknowledges within *Escalate after* (3 minutes by default), the alert widens to every speaker, quiet areas included, and every phone. Acknowledging, any feedback, a snooze or the situation clearing stops it. There's also an *Acknowledge latest alert* button and a `house_watch.acknowledge` service.
- **Announcement script.** If you use a script, House Watch passes `message` and, when it wants specific panels, `speakers` (a list of media players). A script that ignores `speakers` simply announces everywhere.
- LLM alerts spend a daily speaking budget; beyond it they become advisories. Shadow mode records LLM findings without delivering them.

## Personality

The *Personality* select (Off, Mild, Cheeky, Snarky) controls how reminders sound. Overnight, the LLM writes a small bank of lines for each always-tell-me rule, with fact slots (`{name}`, `{minutes}`, `{count}`) filled in when spoken, so the facts are always exact and nothing waits on the model at alert time. Lines are checked before they're kept: the fact slot must be there, at most 20 words, nothing a child shouldn't hear. House Watch picks a line it hasn't used recently, and switches to "it keeps happening" lines after the third time in a week.

Danger stays plain: the first alert about something is always the bare facts. Personality is for advisories and repeat reminders. LLM headlines follow the *Personality* text in settings, with alerts kept factual.

## Vision

Pick the outdoor cameras House Watch may look through (never indoor or bedroom cameras). When a person turns up at night or while everyone is away, or a vehicle turns up at any time, it keeps a snapshot from the camera on the same device (or in the same area) at the moment of detection, so a passing car is still in frame, and asks the AI Task to describe it: people, clothing, vehicle type, colour and livery. The description goes into the judgement and the finding, so "unknown vehicle" can become "red postal van". The model is told to describe, never to identify people. Looks run first in the queue with a 12 second limit, and two jobs run at once, so a look doesn't wait behind routine judgements. The AI Task needs a vision-capable model.

**Talk back** (off by default): at night or when away, for a real alert with a person in view, House Watch says one fixed line through that camera's own speaker, if it has one, at most once per visit. Only the clothing is filled in ("Hello, you in the white hoodie. You're on camera, and the household has been told you're here."). The line is configurable.

## Ask why, and tell it what you want

House Watch registers an LLM API called **House Watch**. Select it on a conversation agent (an Ollama agent works) and type to it in Assist:

- "What changed in the last half hour?" It lists recent state changes, whether or not it thought they mattered.
- "What did you notice overnight?" or "Why did you announce the side door?" It answers from its own records: the reasons, evidence, profile, rarity and where it sent things.
- "The gate opening at 8 on weekdays is the school run." It offers to remember that as standing guidance, which is read before every judgement.
- "Don't tell me about that again." It offers to silence that situation, for some hours or for good. Always-tell-me rules can only be paused for 24 hours by chat; edit the rule to change it for good.
- "Undo that."

Every change is previewed and needs a yes. Only Home Assistant administrators can change anything; everyone else can ask. The tools can't control devices. Guidance is also listed in `sensor.house_watch_guidance` and editable under *Configure → Standing guidance*, and through `house_watch.add_guidance` / `house_watch.remove_guidance`.

## Self-monitoring

`sensor.house_watch_health` checks the LLM, the announcement path and speakers, the queue, the worker and whether events are still arriving. If it stays degraded or failed for 3 minutes, House Watch raises an alert about itself ("House Watch needs a look: the language model isn't answering"), and clears it when it recovers. For a dead-man check from outside Home Assistant, watch that sensor or `seconds_since_last_event` from another system.

## Entities

One **House Watch** device holds everything:

- `sensor.house_watch_profile`: Home, Night or Away (alarm panel, then presence, then darkness).
- `select.house_watch_profile_override`: Automatic, or force a profile.
- `select.house_watch_personality`: Off, Mild, Cheeky or Snarky.
- `sensor.house_watch_last_finding`: latest headline, with the full explanation as attributes.
- `sensor.house_watch_open_advisories`: count, with items in attributes.
- `sensor.house_watch_health`: ok / degraded / failed, with each check and a `problems` list as attributes.
- `sensor.house_watch_guidance`: standing guidance, items in attributes.
- `sensor.house_watch_last_seen`: the latest camera description, with timing.
- `binary_sensor.house_watch_llm_available`.
- `event.house_watch_finding`: one event per finding.
- Switches: speak alerts, shadow mode, LLM triage, situation review, vision, talk back.
- Numbers: evidence window, rarity threshold, review interval, cooldown, daily speaking budget, late-speaking limit (judgements that arrive later than this are recorded and pushed but not spoken; nothing is dropped), long-running threshold, escalate after, windy gust.
- Buttons: acknowledge latest alert, and feedback on the latest finding.

## Services

- `house_watch.get_findings`: recent findings with evidence, reasons and delivery decisions.
- `house_watch.acknowledge`: stop an alert escalating.
- `house_watch.feedback`: useful, not_useful or never.
- `house_watch.snooze` / `house_watch.unsnooze`: by dedupe key.
- `house_watch.add_guidance` / `house_watch.remove_guidance`.

## Setup

1. Install through HACS as a custom repository, restart, and add **House Watch**.
2. Add an AI Task to your LLM integration (for Ollama: the integration's *Add AI Task* option) and pick it in House Watch's settings. Use a vision-capable model if you want camera descriptions.
3. In **House notes**, describe anything Home Assistant can't know: which camera watches which door, which cameras are next to each other, routines. The model reads these before every judgement.
4. Optionally set a weather entity plus live rain-rate and wind-gust sensors (the weather goes to every judgement, and any open door, window or gate is reviewed while it rains or gusts pass the *Windy gust* setting), a darkness sensor, people, alarm panel, speakers and quiet areas (or an announcement script), phone notify services, and outdoor cameras.
5. In **Known plates**, list your household's and regular visitors' vehicles, one per line, such as `ABC123, ABC1Z3 = Sam's ute`. Put a camera's usual misreads before the `=` with the real plate; the name is optional. Known vehicles are never news on their own, and the name is used in headlines and chat instead of "unfamiliar car". Matching is exact (ignoring spaces and punctuation), so a stranger's plate one character off is never mistaken for yours.
6. Add any *always tell me* rules from the integration page.
7. To chat with it, add a conversation agent to your LLM integration and select the **House Watch** LLM API on it.
8. Leave shadow mode on for a couple of weeks, review what it would have said, then turn shadow mode off and speaking on.

House notes, guidance, known plates and anything else specific to your home are stored only in your Home Assistant configuration, never in this repository.

## How the code is laid out

House Watch is built as a graph of small nodes. Each file does one job, starts with a comment saying what goes in and what comes out, and every node in a stage takes the same input and gives the same output. `watcher.py` only wires the stages together; read it top to bottom to follow one state change from start to finish.

| Folder | Stage | In → out |
| --- | --- | --- |
| `ingest/` | Gates drop what isn't worth watching (unwatched domain, unavailable, attribute-only, ignored, text sensor, replay); enrichers add event details, colour, plate owner and who pressed it | state change → Observation |
| `learn/` | Timeline, last motion, when each thing entered its state, the picture of normal, and the history bootstrap | Observation → updated baseline |
| `detect/` | Gather evidence, then one detector per reason: rare for the time, new entity, unexplained opening, away activity, unknown plate, numeric spike | Moment → reason or nothing |
| `batch/` | Early snapshot, wait 20 s, split into 12s, prioritise | candidates → jobs |
| `judge/` | Ask the LLM (one place), build prompts, validate answers, fall back when it's down | job → Finding |
| `deliver/` | Snoozed, cooldown, route, too late to speak, pick panels and phones, speak, push, talk back, escalate | Finding → speech, push, advisory |
| `rules/` | Always-tell-me rules: matches, due, headline | state → Finding |
| `review/` | In scope, wet or windy opening, always on, longer than usual | every state → review job |
| `health/` | Checks, and a self-alert after 3 minutes | vitals → health, Finding |
| `personality/` | The phrase bank and its nightly writer | rules → lines |
| `household/` | Acknowledge, feedback, snooze, guidance, undo | what people say → memory |
| `findings/` | Resolve and look up findings | findings → views |

Shared by everything: `house/` is a read-only view of the house right now (settings, entity info, people, profile, weather); `memory.py` is everything House Watch remembers, with one load and one save; `models.py` holds the plain data passed between nodes. Tests: `tests/test_nodes.py` has one small test per node; the other test files run House Watch end to end.

## Privacy

No cloud calls are made by this integration. Prompts and camera snapshots go to the AI Task entity you choose; use a local one to keep data at home. Snapshots taken at detection are kept in a `house_watch` folder under your local media directory, newest 40 only. Phone pushes travel through your notify service, which for the mobile app means its push relay when you're away from home. Text from devices (names, detected plates) is passed as data, and the model's output can only produce a recorded finding.
