# House Watch

A Home Assistant integration that keeps an eye on the whole house and tells you when something deserves attention. It learns what normal looks like from the event stream, gathers evidence around anything unusual, and asks a local LLM whether it matters. Everything runs locally.

> **Proof of concept.** Shadow mode is on by default: the LLM's judgements are recorded but never delivered, and speaking is off until you turn it on.

## How it works

1. **Watches everything.** Every state change in the common device domains is observed. There is no opt-in list. Entities carrying the ignore label (default `house_watch_ignore`), diagnostic and config entities, and House Watch's own entities are skipped. Numeric sensors are judged by value against their normal for the hour, not on every tick.
2. **Learns normal.** For every entity it counts how often each state happens per hour of day, weekday or weekend, and whether anyone was home; how long active states usually last; and the usual value of numeric sensors. It bootstraps from the last 28 days of recorder history, then keeps learning.
3. **Gathers evidence.** For each change it looks at what happened just before on the same device or in the same area: access-control grants, locks unlocking, covers being commanded, button presses, motion and person detection.
4. **Shortlists.** A change becomes a candidate when it is rare for the time, comes from a never-seen entity, is an opening with no request and nobody nearby at night or while away, is activity while away, involves an unfamiliar number plate, or is a numeric value far from normal.
5. **Judges.** Candidates arriving within 20 seconds are batched into one call to an AI Task entity (for example from the Ollama integration). The model answers in a fixed structure: ignore, log, advise or alert, a short headline, a reason, and a dedupe key. Answers that don't validate are dropped. The model can't control anything.
6. **Situation review.** Every few minutes, things that have been on, open or running longer than usual are handed to the model to spot problems no rule describes, such as heating running with a door open.
7. **Always tell me.** A small set of rules you configure in the UI as a deterministic floor. They fire without the LLM.

## Delivery

| Severity | Where |
| --- | --- |
| Alert | Announcement (script or TTS to chosen speakers) when *Speak alerts* is on, plus phone push |
| Advise | `sensor.house_watch_open_advisories` (list in attributes), plus phone push when away |
| Log | History only |

When everyone is away, findings go to phones only. Alerts from the LLM spend a daily speaking budget; beyond it they become advisories. Phone notifications carry Useful, Not useful and Never-for-this buttons. *Never* suppresses that situation's dedupe key.

## Entities

One **House Watch** device holds everything:

- `sensor.house_watch_profile`: Home, Night or Away (alarm panel, then presence, then darkness).
- `select.house_watch_profile_override`: Automatic, or force a profile.
- `sensor.house_watch_last_finding`: latest headline, with the full explanation as attributes.
- `sensor.house_watch_open_advisories`: count, with items in attributes.
- `sensor.house_watch_health`: ok / degraded / failed, with each check as an attribute.
- `binary_sensor.house_watch_llm_available`.
- `event.house_watch_finding`: one event per finding.
- Switches: speak alerts, shadow mode, LLM triage, situation review.
- Numbers: evidence window, rarity threshold, review interval, cooldown, daily speaking budget, stale request limit, long-running threshold.
- Buttons: feedback on the latest finding.

## Services

- `house_watch.get_findings`: recent findings with evidence, reasons and delivery decisions. Use it to ask why something was said.
- `house_watch.feedback`: useful, not_useful or never.
- `house_watch.snooze` / `house_watch.unsnooze`: by dedupe key.

## Setup

1. Install through HACS as a custom repository, restart, and add **House Watch**.
2. Add an AI Task to your LLM integration (for Ollama: the integration's *Add AI Task* option) and pick it in House Watch's settings.
3. Optionally set a darkness sensor, people, alarm panel, an announcement script or TTS plus speakers, and phone notify services.
4. Add any *always tell me* rules from the integration page.
5. Leave shadow mode on for a couple of weeks, review `house_watch.get_findings`, then turn shadow mode off and speaking on.

House notes, known plates and anything else specific to your home are stored only in your Home Assistant configuration, never in this repository.

## Privacy

No cloud calls are made by this integration. Prompts go to the AI Task entity you choose; use a local one to keep data at home. Text from devices (names, detected plates) is passed as data, and the model's output can only produce a recorded finding.
