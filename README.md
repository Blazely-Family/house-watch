# House Watch

A Home Assistant integration that keeps an eye on the whole house and tells you when something deserves attention. It learns what normal looks like from the event stream, gathers evidence around anything unusual, and asks a local LLM whether it matters. Everything runs locally.

> **Proof of concept.** Shadow mode is on by default: the LLM's judgements are recorded but never delivered, and speaking is off until you turn it on.

## How it works

1. **Watches everything.** Every state change in the common device domains is observed. There is no opt-in list. Entities carrying the ignore label (default `house_watch_ignore`), every entity of a device carrying it, diagnostic and config entities, helpers derived from other entities (groups, min/max, integrals, utility meters, statistics, derivatives, times of day, thresholds, trends) and House Watch's own entities are skipped. Numeric sensors are judged by value against their normal for the hour, not on every tick. Power and voltage meters you pick in the settings are handled differently: see *Power* below.
2. **Learns normal.** For every entity it counts how often each state happens per hour of day, weekday or weekend, and whether anyone was home; how long active states usually last; and the usual value of numeric sensors. It bootstraps from the last 28 days of recorder history, then keeps learning. Give an entity a new entity id and what was learned about it moves with it, as do any settings or always-tell-me rules that pick it.
3. **Gathers evidence and joins the dots.** For each change it looks at what happened just before on the same device or in the same area: access-control grants, locks unlocking, covers being commanded, button presses, motion and person detection. A device and the device it hangs off count as one thing, so a badge at a gate also explains the gate's travel timer, which lives on its own device underneath it. Then code, not the model, does the looks a person would do every time: what else changed anywhere in the house just before, what this change usually follows (learned by counting, for example "usually follows the doorbell, 12 of 14 times"), whether that usual cause is missing this time, how often it has happened before and how long it usually lasts.
4. **Shortlists.** A change becomes a candidate when it is rare for the time, comes from an entity added to Home Assistant in the last week, is an opening with no request and nobody nearby at night or while away, is activity while away, involves a number plate that isn't on the known list, isn't a likely misread of one that is, and hasn't been seen on three earlier days (repeat sightings within 15 minutes count as one visit), or is a numeric value far from normal for the hour (by at least 4 standard deviations and 20%). A power reading has to stay that far out for *Unusual power for at least* (3 minutes by default) before it counts, so one stray sample is never news, and readings still being timed are not learned as normal.
5. **Judges.** Candidates arriving within 20 seconds are batched into one call to an AI Task entity (for example from the Ollama integration). The brief carries the joined dots and House Watch's own earlier findings about the same things (how many in the last two weeks, how they were judged, what the household said), so it isn't starting from nothing each time. The model answers in a fixed structure: ignore, log, advise or alert, a short headline, a reason, and a dedupe key. Answers that don't validate are dropped. The model can't control anything. Every brief also says how guarded the house is ("someone is home, no alarm is armed", "nobody is home, the alarm is armed (armed away)"), from the people and the alarm panel picked in Configure. The model is told that people moving about inside and opening inside doors is ordinary life while someone is home and no alarm is armed, at any hour, and that it matters when nobody is home or an alarm is armed, most of all when something on the outside (a door or window opening, glass breaking, a person seen outside) happened just before.
6. **Situation review.** Every few minutes, things that have been on, open or running longer than usual are handed to the model to spot problems no rule describes, such as heating running with a door open. It also checks any cover against the cover it hangs off (a travel timer under the real door, say): they are one physical thing, so one saying open while the other says closed for longer than *Linked covers disagree for at least* is put up for review as a likely stuck sensor. Durations survive restarts, and things that have held one state for over a week without ever being seen otherwise (a fridge plug, an always-on screen) are treated as their normal state.
7. **Always tell me.** A small set of rules you configure in the UI as a deterministic floor. They fire without the LLM.

## Power: appliances, unexplained load, voltage and plugs

Raw watts mean little to a language model, and "unusual for this hour" is the wrong test for anything that runs in bursts: a hot water cylinder reheating looks like a huge spike every time. So you can pick meters in the settings, and House Watch turns their readings into plain facts. The model never sees the numbers.

- **Appliance power meters.** Each becomes *started* and *stopped* (at the *Load running threshold*, stopping below half of it). A start or stop is never judged on its own; it sits in the recent activity so it can explain other things, such as a jump at the main meter or a pump running after a tap opened. House Watch learns how often each runs and for how long, and raises one that has run more than twice its usual time.
- **Whole-house or phase power meters.** House Watch works out which appliance is on which meter by matching each start to the step it causes, takes the running appliances off, and compares what's left with the quietest that meter has been in the last hour. Extra at or above the *Unexplained load threshold* that lasts *Unexplained load for at least* is raised, once, with the appliances running at the time and how often extra load that size has been seen before. Episodes are remembered by size, so something that often runs for ten minutes isn't raised at five.
- **Supply voltage sensors.** Raised when one stays outside *Voltage low* to *Voltage high* for a minute (216 to 253 V by default, which is 230 V +10% / -6%; set them for your own supply), and closed when it comes back.
- **Plug power meters.** The power sensors built into smart plugs. A plug is raised as soon as it draws within the *Plug near rating margin* of the *Plug rating* (10% of 2,400 W by default, so from 2,160 W; set the rating for your own plugs, such as 3,600 W for 15 A ones), with how often it has been that close before and for how long, and closed when it drops well back. One rating covers every picked plug. A plug can be picked as an appliance meter too.

A picked meter is always watched for this job, even if it's a helper or carries the ignore label, and it skips the "unusual value for the hour" test. The exception is a plug meter that isn't also an appliance meter: it is checked against its rating and still judged by value like any other power sensor. When you first pick meters, House Watch replays up to 28 days of their recorded history through the same logic, so it knows how your appliances usually run from day one.

## Layout: how someone would have walked there

A door opening means more once you know where it leads. Under *Configure → House layout* you can describe the house as places and the ways between them, and House Watch reads that as a map. The text is for you to write and for code to read; the model never sees it, only what code works out from it. When a door or window in the layout opens, the judge is told:

- **Where it is.** "Back Door leads outside: Kitchen to Yard. Cameras that see Yard: Yard." An inside door, a balcony door off the ground and a window nobody could climb to are each said plainly.
- **Whether a walk from an earlier door fits.** It looks at the doors that opened in the last few minutes (the *Route look-back* setting) and checks the map: "A walk from Back Door (opened 40 s earlier) to here fits: through Kitchen and Hall, staying inside." A door standing open counts as a way through. If every way needs a sensored door that stayed shut, it says so, which usually means two people, or someone who was already there.
- **How someone outside would have to get there**, when no walk fits: which outside doors and unsensored windows lead to it without opening anything else with a sensor, and whether any of them opened.
- **Whether anyone was seen inside first**, for a door or window that leads outside. Someone opening a door from the inside walks up to it, so the room behind it usually sees them: "Movement was seen in Kitchen 20 s before it opened", or "No movement was seen in Kitchen in the 5 min before it opened". The room is the inside place the layout gives for the door, matched by name to a Home Assistant area. A room with no motion sensor is said to be that ("Landing has no motion sensor, so nobody would have been seen inside before it opened"), so a room nobody can be seen in never reads as a room nobody was in. If no area has that name, nothing is said.
- **Who could have opened an inside door.** A door between two rooms has people on both sides of it whenever the house is lived in, so it is read with the state of the house: "Right now someone is home, no alarm is armed: anyone inside could have opened it", "Right now nobody is home, no alarm is armed", or "Right now someone is home, the alarm is armed (armed night)".

The check is exact, done by code on the map. What it means is left to the judge, which also has the weather, who is home and the time of day.

A door or window sensor shows it opening, not its glass breaking, so the layout also says where the glass is. If a camera listens for glass break, put that sensor in brackets on its `Camera:` line. When it fires it always goes to the judge, with which camera heard it and what it sees, the door and window glass there (glass doors, windows that open and fixed panes, with or without a sensor), and whether any of it opened: "It was heard by the Yard camera, which sees Yard. Door and window glass there: Kitchen Window and a fixed pane in Study. None of those with a sensor opened in the last 5 min; a sensor shows a door or window opening, not its glass breaking." A camera with no glass near it says that instead, which is how a dropped bottle at the gate reads differently from a pane at the back door.

Chat can ask the map too: "how could someone get from the study to the shed?" lists every sensible way, the inside one first.

The layout is plain text, one block per place and one exit per line:

```
## Inside
Hall - the middle of the house
  n: Kitchen (open)
  e: Study (door) [Study Door]
  s: Porch, front door [Front Door]
  up: Landing

Kitchen
  w: Yard, back door [Back Door], [cover.back_door_motor]
  n: window, onto the Yard [Kitchen Window]

Study
  e: window
  s: window, fixed, onto the Yard

Landing
  w: Deck (glass) [Deck Door]

## Outside
Porch
  w: Yard (open)
  Camera: Porch

Yard
  Camera: Yard [Yard Glass break]

Deck - off the ground, over the porch
  e: Landing (glass)
```

- A line starting with `#` is a heading. Places under a heading with "outside" in it are outside.
- A place is a line at the margin with indented lines under it. Its name is everything before ` (` or ` - `. "off the ground" on that line marks a balcony or roof: outside, but not a way in.
- Each indented line is one exit: a direction, a colon, then the place it leads to, named exactly as that place is. An exit written on one side counts for both. `up` and `down` are stairs.
- A sensor goes in `[square brackets]`, by the entity's name or its entity id. A door with more than one sensor (a contact and a motor, say) lists each in its own brackets and they count as the one door.
- An exit that says "window" is a window; add "off the ground" for one nobody could climb through, "fixed" for one that does not open (it is glass, but not a way in), and "onto" a place for the outside place it faces.
- A door that says "glass" after the place it leads to is a glass door.
- `Camera: Name` lines list the cameras that see a place. A sensor in brackets on one is that camera's glass-break sensor.
- Other indented lines are notes and are left alone.

Before anything is saved, the next step reads it back: how many places and doors it found, sensor names with no entity, names more than one entity answers to, exits that lead to no known place, and places with no way in or out. Doors without a sensor still belong in the layout: they are how people get about without being seen.

## Patrol and the notebook

Everything above starts with code picking a change out: a detector decides it might matter, and only then is the model asked. That works for what the detectors were written for, and misses whatever nobody thought to write one for. The patrol is the other way round. Turn on the *Patrol* switch and every few minutes (the *Patrol interval*) the model is shown everything that happened since its last look, as one picture, and judges it the way someone who lives there would.

> **On trial.** The switch is off by default, and a patrol is recorded only: nothing it says is spoken, pushed or put on the advisory list, whatever the other switches say. Read what it would have said, then decide whether it has earned a voice.

**What it reads.** One line per thing that happened, oldest first, with the facts code worked out at that moment indented underneath: where a door leads, whether a walk from an earlier door fits, whether anyone was seen inside first, what glass a camera could have heard.

```
- 14:02:00 Back Door in Kitchen: opened, 2 times (last 14:04:10)
    * Back Door leads outside: Kitchen to Yard. Cameras that see Yard: Yard.
    * Movement was seen in Kitchen 20 s before it opened.
- 14:04:00 Deck Door in Landing: opened
    * Deck Door leads outside: Landing to Deck, which is off the ground.
    * No movement was seen in Landing in the 5 min before it opened.
- Not listed: 5 changes that are usual for this time of day (Hall Motion 3, Kitchen Motion 2).
```

The same thing happening again is folded into its first line. Something that happens at this hour on most days, that code has nothing to say about and no detector picked out, is counted in the last line, not listed; a door, gate or window opening is always listed. If nothing but the routine happened, the model isn't asked at all. Numeric readings are left out.

**The notebook.** The model can't remember one look at the next, so it keeps a notebook, and code keeps the book. A note is something learned about this house ("Back Door, weekday afternoons: usually opens a few times when the dog goes out"), written once and filed under every subject it is about. On each look it is handed the pages about what just happened, and nothing else.

- **Subjects are a closed list**, made by code from each look: the thing itself, its room, the door's name and the places either side of it in the layout, the stretch of the week ("weekday mornings", "weekend nights"), and whatever holds right now ("nobody home", "wet weather", "windy weather"). A note can only be filed under subjects from that look, so the same thing is always filed in the same place and a note always hangs off something real.
- **Notes are counted by the day.** When what happened fits a note on its pages the model says so, and code counts it once per day; the same when something goes against it. A note reads back as "held on 9 days, went wrong on 1", so the model, and you, can tell a habit from a guess.
- **Notes have to earn their place.** One that never holds again within a week of being written is dropped, as is one that has gone wrong on three days and more often than it held. A subject holds eight notes; past that the least proven makes way. A note with a clock time in it is a diary entry and isn't kept, and no more than three are kept from one look.
- **You can read it and strike from it.** *Configure → Notebook* lists every note with its subjects and its record; delete a line to strike that note. A struck note is gone, and the model is told not to write it again. `sensor.house_watch_notebook` holds the most proven notes, `house_watch.get_notebook` returns all of them with the latest looks (what was read and what was said), and `house_watch.strike_note` strikes one by its number.

**What comes out.** Each look answers ignore, log, advise or alert, like any judgement, plus the notes it wrote and the ones it agreed or disagreed with. `sensor.house_watch_last_patrol` shows the latest look. An advise or alert is also recorded as a finding from `patrol`, so it shows up in the records and in chat ("what did you notice overnight?") marked as not sent. If the model doesn't answer, the look didn't happen: the same events are shown again next time. A patrol that runs out of time never marks the main model as unavailable.

## Second opinion

A small fast model answers in a couple of seconds but can miss things; a thinking model is better and far slower. So thinking is rationed by the clock. Pick a *Second opinion* entity in the settings and anything the fast model wants to **advise** or **alert** on is checked by it, within the *Second opinion time limit* (30 seconds by default). Things it would only log or ignore never get a second look.

- An advisory waits for the second opinion, since nobody is waiting on an advisory.
- An alert is delivered first and checked after. If the second opinion disagrees, the alert is stood down: closed, and it stops escalating.
- If the time runs out, or the answer is unusable, the first answer stands. A slow second opinion never marks the main model as unavailable.

The entity can be an AI Task with thinking switched on, or a conversation agent. A conversation agent can also use the lookup tools below before it answers. Give that agent the **House Watch** tools only, never device control: it reads text that comes from outside the house (number plates, detected text), so it should be able to look at anything and touch nothing. The *Second opinion* switch turns it off without clearing the setting, and each finding records what the second opinion said.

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

Pick the outdoor cameras House Watch may look through (never indoor or bedroom cameras). When a person turns up at night or while everyone is away, or a vehicle turns up at any time, it keeps a snapshot from the camera on the same device (or in the same area) at the moment of detection, so a passing car is still in frame, and asks the AI Task to describe it: people, clothing, vehicle type, colour and livery. The description goes into the judgement and the finding, so "unknown vehicle" can become "red postal van". The model is told to describe, never to identify people. Looks run first in the queue with a 20 second limit, and two jobs run at once, so a look doesn't wait behind routine judgements. The AI Task needs a vision-capable model.

**Talk back** (off by default): at night or when away, for a real alert with a person in view, House Watch says one fixed line through that camera's own speaker, if it has one, at most once per visit. Only the clothing is filled in ("Hello, you in the white hoodie. You're on camera, and the household has been told you're here."). The line is configurable.

## Ask why, and tell it what you want

House Watch registers an LLM API called **House Watch**. Select it on a conversation agent (an Ollama agent works) and type to it in Assist:

- "What changed in the last half hour?" It lists recent state changes, whether or not it thought they mattered.
- "What did you notice overnight?" or "Why did you announce the side door?" It answers from its own records: the reasons, evidence, profile, rarity and where it sent things.
- "The gate opening at 8 on weekdays is the school run." It offers to remember that as standing guidance, which is read before every judgement.
- "Don't tell me about that again." It offers to silence that situation, for some hours or for good. Always-tell-me rules can only be paused for 24 hours by chat; edit the rule to change it for good.
- "Undo that."
- "What happened overnight?" or "What happened in the last 24 hours?" At any time, for any stretch from 1 to 72 hours, it sums up what it raised, each door, gate, window and lock that opened (how often, for how long, and whether it is still open), movement, camera and button events, safety sensors, how the appliances you picked ran, anything that dropped offline for more than five minutes, and the longest stretch in which nothing stirred. The counts are worked out by code from recorded history, so the model only has to read them out.
- "How could someone get from the study to the shed?" or "How would someone outside get to the study door?" With a layout written (see *Layout* above), it answers from the map: the rooms passed, the doors with sensors on the way, whether it stays inside and whether it uses the stairs.
- "What caused that jump at 11?" It can look things up in Home Assistant's recorded history: what one sensor or device did over the last hours (lowest, highest, and how often it rose and for how long), everything that changed around a finding or a time, and how often a thing happens. These lookups are read-only, cover only what House Watch watches (plus the meters you picked), and never people's whereabouts.

Every change is previewed and needs a yes. Only Home Assistant administrators can change anything; everyone else can ask. The tools can't control devices. Guidance is also listed in `sensor.house_watch_guidance` and editable under *Configure → Standing guidance*, and through `house_watch.add_guidance` / `house_watch.remove_guidance`.

## Self-monitoring

`sensor.house_watch_health` checks the LLM, the announcement path and speakers, the queue, the worker and whether events are still arriving. If it stays degraded or failed for 3 minutes, House Watch raises an alert about itself ("House Watch needs a look: the language model isn't answering"), and clears it when it recovers. For a dead-man check from outside Home Assistant, watch that sensor or `seconds_since_last_event` from another system.

A model that has just restarted (a local Ollama, say) has to load before it can answer, which can take a minute or more. If House Watch gave up first, the dropped connection would make Ollama throw the half-finished load away, and every later call would start the load again and be cut off the same way. So until the model has answered once since start-up or its last failure, every call to it gets at least the *Model warm-up time limit* (3 minutes by default). After the first answer, calls go back to their normal limits.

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
- `sensor.house_watch_notebook`: how many notes the patrol has written, with the most proven in attributes.
- `sensor.house_watch_last_patrol`: what the patrol made of its latest look, with what it read and wrote in attributes.
- `binary_sensor.house_watch_llm_available`.
- `event.house_watch_finding`: one event per finding.
- Switches: speak alerts, shadow mode, LLM triage, situation review, vision, talk back, second opinion, patrol.
- Numbers: evidence window, route look-back, rarity threshold, review interval, cooldown, daily speaking budget, late-speaking limit (judgements that arrive later than this are recorded and pushed but not spoken; nothing is dropped), long-running threshold, linked covers disagree for at least, escalate after, windy gust, load running threshold, unexplained load threshold, unexplained load for at least, voltage low, voltage high, plug rating, plug near rating margin, unusual power for at least, second opinion time limit, model warm-up time limit, patrol interval.
- Buttons: acknowledge latest alert, and feedback on the latest finding.

## Services

- `house_watch.get_findings`: recent findings with evidence, reasons and delivery decisions.
- `house_watch.acknowledge`: stop an alert escalating.
- `house_watch.feedback`: useful, not_useful or never.
- `house_watch.snooze` / `house_watch.unsnooze`: by dedupe key.
- `house_watch.add_guidance` / `house_watch.remove_guidance`.
- `house_watch.get_notebook`: the patrol's notes, the struck ones, and what it read and said on its latest looks.
- `house_watch.strike_note`: remove a note by its number.

## Setup

1. Install through HACS as a custom repository, restart, and add **House Watch**.
2. Add an AI Task to your LLM integration (for Ollama: the integration's *Add AI Task* option) and pick it in House Watch's settings. Use a vision-capable model if you want camera descriptions.
3. In **House notes**, describe anything Home Assistant can't know: which camera watches which door, which cameras are next to each other, routines. The model reads these before every judgement.
4. Optionally set a weather entity plus live rain-rate and wind-gust sensors (the weather goes to every judgement, and any open door, window or gate is reviewed while it rains or gusts pass the *Windy gust* setting), a darkness sensor, people, alarm panel, speakers and quiet areas (or an announcement script), phone notify services, and outdoor cameras.
5. In **Known plates**, list your household's and regular visitors' vehicles, one per line, such as `ABC123, ABC1Z3 = Sam's ute`. Put a camera's usual misreads before the `=` with the real plate; the name is optional. Known vehicles are never news on their own, and the name is used in headlines and chat instead of "unfamiliar car". Matching against the list is exact (ignoring spaces and punctuation), so a stranger's plate one character off is never mistaken for yours by House Watch's own guess. Some cameras (UniFi Protect, for one) send the runner-up readings they weighed with each plate. When the plate a camera settled on isn't known but one of its own runners-up is, the sighting is treated as that known vehicle misread and shown as `likely_plate`, so you don't have to list every misread by hand.
6. Optionally write the house layout under *Configure → House layout*, so House Watch can work out how someone would have walked to a door. See *Layout* above.
7. Optionally pick power meters: one per appliance or circuit you care about (hot water, dryer, car charger), your whole-house or per-phase meters, a supply voltage sensor, and the meters built into your smart plugs. See *Power* above.
8. Add any *always tell me* rules from the integration page.
9. To chat with it, add a conversation agent to your LLM integration and select the **House Watch** LLM API on it.
10. Optionally add a second AI Task or conversation agent with thinking switched on and pick it as the *Second opinion*.
11. Optionally turn on the *Patrol* switch, so the model also reads everything every few minutes and keeps a notebook. It is recorded only. See *Patrol and the notebook* above.
12. Leave shadow mode on for a couple of weeks, review what it would have said, then turn shadow mode off and speaking on.

House notes, the layout, guidance, known plates, the notebook and anything else specific to your home are stored only in your Home Assistant configuration, never in this repository.

## How the code is laid out

House Watch is built as a graph of small nodes. Each file does one job, starts with a comment saying what goes in and what comes out, and every node in a stage takes the same input and gives the same output. `watcher.py` only wires the stages together; read it top to bottom to follow one state change from start to finish.

| Folder | Stage | In → out |
| --- | --- | --- |
| `ingest/` | Gates drop what isn't worth watching (unwatched domain, unavailable, attribute-only, ignored, text sensor, replay); enrichers add event details, colour, the known plate a misread most likely is, plate owner and who pressed it | state change → Observation |
| `power/` | Meters picked in the settings: is this appliance running, is this supply carrying more than the appliances explain, is the voltage in range, is this plug near its rating | reading → fact in words, or nothing |
| `learn/` | Timeline, last motion, when each thing entered its state, the picture of normal, which changes follow which, the history bootstraps, and carrying it all across when an entity is given a new entity id | Observation → updated baseline |
| `layout/` | The house as a map, with no Home Assistant in it: read the layout text, find the ways between two doors, check which way fits the doors that opened, find the glass a camera could hear, say it in words, and tie sensor names to entities | layout text → map → sentences |
| `detect/` | Gather evidence, what changed just before, join the dots in words, what the layout says about an opening or about glass a camera heard break, whether anyone was seen inside first, who could have opened an inside door, then one detector per reason: rare for the time, new entity, unexplained opening, away activity, heard glass break, unknown plate, numeric spike | Moment → reason or nothing |
| `batch/` | Early snapshot, wait 20 s, split into 12s, prioritise | candidates → jobs |
| `judge/` | Ask the LLM (one place), build prompts, validate answers, the timed second opinion, fall back when it's down | job → Finding |
| `deliver/` | Snoozed, cooldown, route, too late to speak, pick panels and phones, speak, push, talk back, escalate | Finding → speech, push, advisory |
| `rules/` | Always-tell-me rules: matches, due, headline | state → Finding |
| `patrol/` | What was seen since the last look, the lines to read (repeats folded, the routine summed up), the subjects the look is about, the notebook and its pages, the brief, the check on the answer, and the runner that keeps it all. Recorded only | everything seen → a look, notes |
| `review/` | In scope, wet or windy opening, always on, longer than usual, and linked covers that disagree | every state → review job |
| `health/` | Checks, and a self-alert after 3 minutes | vitals → health, Finding |
| `personality/` | The phrase bank and its nightly writer | rules → lines |
| `household/` | Acknowledge, feedback, snooze, guidance, undo | what people say → memory |
| `findings/` | Resolve and look up findings | findings → views |
| `lookup/` | Read-only questions about recorded history, for chat and the second opinion: which entity, its history, what changed around a moment, how often, what happened over the last hours, and the ways between two places | question → small dict of facts |

Shared by everything: `house/` is a read-only view of the house right now (settings, entity info, people, profile, how guarded it is, weather, the layout tied to this house's entities), plus the helper that follows a renamed entity into the settings; `memory.py` is everything House Watch remembers, with one load and one save; `models.py` holds the plain data passed between nodes. Tests: `tests/test_nodes.py`, `tests/test_join_dots_nodes.py` and the tops of `tests/test_what_happened.py` and `tests/test_layout.py` have one small test per node; the other test files run House Watch end to end.

## Privacy

No cloud calls are made by this integration. Prompts and camera snapshots go to the AI Task entity you choose; use a local one to keep data at home. Snapshots taken at detection are kept in a `house_watch` folder under your local media directory, newest 40 only. Phone pushes travel through your notify service, which for the mobile app means its push relay when you're away from home. Text from devices (names, detected plates) is passed as data, and the model's output can only produce a recorded finding.
