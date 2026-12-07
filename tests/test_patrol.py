"""The patrol: what was seen becomes lines, the lines become a look, the look fills its notebook.

The house here is made up: a hall and a kitchen downstairs, a landing
upstairs with a deck off it, and a yard out the back.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_watch.const import CONF_LAYOUT, DOMAIN
from custom_components.house_watch.detect.inside_door import inside_door
from custom_components.house_watch.detect.inside_first import inside_first, room_behind
from custom_components.house_watch.layout.match import make_plan
from custom_components.house_watch.layout.read_layout import read_layout
from custom_components.house_watch.models import Observation
from custom_components.house_watch.patrol.digest import build_digest, in_words
from custom_components.house_watch.patrol.feed import FEED_SECONDS, Seen, note_seen, since
from custom_components.house_watch.patrol.notebook import MAX_PER_SUBJECT, UNPROVEN_DAYS, Notebook
from custom_components.house_watch.patrol.prompt import build_brief, structure
from custom_components.house_watch.patrol.read_answer import MAX_NEW_NOTES, file_note, read_answer
from custom_components.house_watch.patrol.subjects import stretch_of_week, subjects_for

LAYOUT = """\
## Inside
Hall
  n: Kitchen (open)
  up: Landing
  e: Study (door) [Study Door]

Kitchen
  w: Yard, back door [Back Door]
  n: window [Kitchen Window]

Study
  e: window

Landing
  w: Deck (glass) [Deck Door]

## Outside
Yard
  Camera: Yard

Deck - off the ground, over the yard
  e: Landing (glass)
"""

ENTITIES = [
    ("binary_sensor.back_door", "Back Door"),
    ("binary_sensor.deck_door", "Deck Door"),
    ("binary_sensor.study_door", "Study Door"),
    ("binary_sensor.kitchen_window", "Kitchen Window"),
]
PLAN = make_plan(read_layout(LAYOUT), ENTITIES)
NOW = 1_800_000_000.0
DAY1, DAY2, DAY3 = "2027-01-15", "2027-01-16", "2027-01-17"


def _clock(ts: float) -> str:
    return f"t+{ts - NOW:.0f}"


def _obs(entity_id: str, name: str, ago: float = 0, new="on", old="off", cls=None, area=None, **attrs) -> Observation:
    domain = entity_id.split(".")[0]
    return Observation(NOW - ago, entity_id, domain, name, old, new, device_class=cls, area_name=area, attrs=attrs)


def _door(name: str = "Back Door", ago: float = 0, new: str = "on", area: str | None = "Kitchen") -> Observation:
    entity_id = "binary_sensor." + name.lower().replace(" ", "_")
    return _obs(entity_id, name, ago, new, "off" if new == "on" else "on", "door", area)


def _motion(area: str, ago: float = 0, new: str = "on") -> Observation:
    return _obs(f"binary_sensor.{area.lower()}_motion", f"{area} Motion", ago, new, "off", "motion", area)


# --- feed ---------------------------------------------------------------------


def test_the_feed_keeps_half_an_hour_and_gives_back_what_came_after_a_moment() -> None:
    feed: deque[Seen] = deque()
    note_seen(feed, Seen(_door(ago=FEED_SECONDS + 60)))
    note_seen(feed, Seen(_door(ago=120)))
    note_seen(feed, Seen(_motion("Hall", ago=10)))
    assert [seen.obs.name for seen in feed] == ["Back Door", "Hall Motion"]
    assert [seen.obs.name for seen in since(feed, NOW - 60)] == ["Hall Motion"]
    assert since(feed, NOW) == []


# --- digest -------------------------------------------------------------------


def test_what_happened_is_said_in_words() -> None:
    assert in_words(_door()) == "Back Door in Kitchen: opened"
    assert in_words(_door(new="off")) == "Back Door in Kitchen: closed"
    assert in_words(_motion("Hall")) == "Hall Motion in Hall: detected"
    assert in_words(_obs("binary_sensor.yard_person", "Yard Person")) == "Yard Person: detected"
    assert in_words(_obs("button.gate", "Gate button", by="Sam")) == "Gate button: pressed (by=Sam)"
    doorbell = _obs("event.bell", "Doorbell", new="press", old=None, event_type="press")
    assert in_words(doorbell) == "Doorbell: press"
    assert in_words(_obs("cover.garage", "Garage", new="opening", old="closed")) == "Garage: closed -> opening"


def test_repeats_are_folded_and_the_first_time_keeps_its_facts() -> None:
    seen = [
        Seen(_door(ago=60), ["Back Door leads outside: Kitchen to Yard."]),
        Seen(_door(ago=50, new="off")),
        Seen(_door(ago=40), ["A later fact."]),
        Seen(_motion("Hall", ago=30, new="off")),  # movement stopping is never a line
        Seen(
            _obs("binary_sensor.yard_person", "Yard Person", ago=20, new="off", old="on")
        ),  # nor a person leaving view
    ]
    digest = build_digest(seen, _clock)
    assert digest.lines == [
        "t+-60 Back Door in Kitchen: opened, 2 times (last t+-40)",
        "t+-50 Back Door in Kitchen: closed",
    ]
    assert digest.facts == [["Back Door leads outside: Kitchen to Yard."], []]
    assert [obs.new for obs in digest.shown] == ["on", "off"] and digest.routine is None


def test_the_routine_is_summed_up_but_an_opening_is_always_listed() -> None:
    seen = [Seen(_motion("Hall", ago=90 - n), rarity=0.9) for n in range(3)]
    seen.append(Seen(_motion("Kitchen", ago=20), rarity=0.8))
    seen.append(Seen(_door(ago=10), rarity=0.95))  # as usual as the rest, but it is a door
    seen.append(Seen(_motion("Study", ago=5), rarity=0.01))  # rare for the hour
    seen.append(Seen(_motion("Landing", ago=4)))  # not enough history to call it routine
    seen.append(Seen(_motion("Deck", ago=3), rarity=0.9, judged=True))  # a detector picked it out
    digest = build_digest(seen, _clock)
    assert [line.split(" ", 1)[1] for line in digest.lines] == [
        "Back Door in Kitchen: opened",
        "Study Motion in Study: detected",
        "Landing Motion in Landing: detected",
        "Deck Motion in Deck: detected",
    ]
    assert digest.routine == "4 changes that are usual for this time of day (Hall Motion 3, Kitchen Motion 1)"
    # Nothing but routine: no lines, so the patrol has nothing to ask about.
    assert build_digest(seen[:4], _clock).lines == []


# --- inside first -------------------------------------------------------------


def test_the_room_behind_a_door_is_the_inside_place_it_leads_from() -> None:
    assert room_behind(PLAN, "Back Door") == "Kitchen"
    assert room_behind(PLAN, "Deck Door") == "Landing"
    assert room_behind(PLAN, "Kitchen Window") == "Kitchen"
    assert room_behind(PLAN, "Study Door") is None  # an inside door has no outside to come in from


def test_the_judge_is_told_whether_anyone_was_seen_inside_first() -> None:
    door = _door()

    def sensed(place: str) -> bool | None:
        return {"Kitchen": True, "Landing": False}.get(place)

    timeline = [_motion("Hall", ago=30), _motion("Kitchen", ago=20), door]
    assert inside_first(door, timeline, PLAN, 300, sensed) == ["Movement was seen in Kitchen 20 s before it opened."]
    # Movement somewhere else, too long ago, or stopping doesn't count.
    quiet = [_motion("Hall", ago=30), _motion("Kitchen", ago=400), _motion("Kitchen", ago=10, new="off"), door]
    assert inside_first(door, quiet, PLAN, 300, sensed) == [
        "No movement was seen in Kitchen in the 5 min before it opened."
    ]
    # A room nobody can be seen in is said to be that, never "nobody was there".
    deck = _door("Deck Door", area="Landing")
    assert inside_first(deck, [deck], PLAN, 300, sensed) == [
        "Landing has no motion sensor, so nobody would have been seen inside before it opened."
    ]
    # A window counts like a door.
    window = _obs("binary_sensor.kitchen_window", "Kitchen Window", cls="window")
    assert "No movement was seen in Kitchen" in inside_first(window, [window], PLAN, 300, sensed)[0]
    # Nothing to say: no room of that name in Home Assistant, an inside door, a closing, a thing not in the layout.
    assert inside_first(door, timeline, PLAN, 300, lambda place: None) == []
    assert inside_first(_door("Study Door"), [], PLAN, 300, sensed) == []
    assert inside_first(_door(new="off"), timeline, PLAN, 300, sensed) == []
    assert inside_first(_door("Shed Door"), [], PLAN, 300, sensed) == []


# --- inside doors -------------------------------------------------------------


def test_an_inside_door_is_read_with_who_is_home_and_whether_the_alarm_is_set() -> None:
    study = _door("Study Door", area="Hall")
    assert inside_door(study, PLAN, "someone is home, no alarm is armed", True) == [
        "Right now someone is home, no alarm is armed: anyone inside could have opened it."
    ]
    assert inside_door(study, PLAN, "nobody is home, no alarm is armed", False) == [
        "Right now nobody is home, no alarm is armed."
    ]
    assert inside_door(study, PLAN, "someone is home, the alarm is armed (armed night)", False) == [
        "Right now someone is home, the alarm is armed (armed night)."
    ]
    # Nothing to say: a door that leads outside, a window, a closing, a thing not in the layout.
    assert inside_door(_door("Back Door"), PLAN, "x", True) == []
    assert inside_door(_door("Deck Door"), PLAN, "x", True) == []
    assert inside_door(_obs("binary_sensor.kitchen_window", "Kitchen Window", cls="window"), PLAN, "x", True) == []
    assert inside_door(_door("Study Door", new="off"), PLAN, "x", True) == []
    assert inside_door(_door("Shed Door"), PLAN, "x", True) == []


# --- subjects -----------------------------------------------------------------


def test_the_week_is_cut_into_eight_stretches() -> None:
    monday, saturday = datetime(2027, 1, 11), datetime(2027, 1, 16)
    assert [stretch_of_week(monday.replace(hour=h)) for h in (4, 5, 11, 12, 16, 17, 21, 22)] == [
        "weekday nights",
        "weekday mornings",
        "weekday mornings",
        "weekday afternoons",
        "weekday afternoons",
        "weekday evenings",
        "weekday evenings",
        "weekday nights",
    ]
    assert stretch_of_week(saturday.replace(hour=9)) == "weekend mornings"


def test_a_look_is_about_the_things_in_it_the_places_beside_them_and_the_time() -> None:
    shown = [_door(), _motion("Hall"), _door(new="off")]
    got = subjects_for(shown, PLAN, datetime(2027, 1, 11, 8), ["wet weather"])
    assert got == ["Back Door", "Kitchen", "Yard", "Hall Motion", "Hall", "weekday mornings", "wet weather"]


# --- notebook -----------------------------------------------------------------


def test_a_note_is_filed_under_every_subject_and_counted_by_the_day() -> None:
    book = Notebook()
    note = book.write("  Opens a few times  after 7 ", ["Back Door", "weekday mornings"], NOW, DAY1)
    assert note is not None and note.id == "n1" and note.text == "Opens a few times after 7"
    assert note.line() == "[n1] Back Door, weekday mornings: Opens a few times after 7 (new, not proven yet)"
    assert book.pages(["back door"]) == [note] and book.pages(["Weekday Mornings", "Hall"]) == [note]
    assert book.pages(["Hall"]) == []
    # Agreeing twice in one day counts once; another day counts again. The same for going against it.
    book.agree({"n1"}, DAY1)
    assert note.held == 1
    book.agree({"n1"}, DAY2)
    book.agree({"n1"}, DAY2)
    book.disagree({"n1"}, DAY2)
    book.disagree({"n1"}, DAY2)
    assert (note.held, note.against) == (2, 1)
    assert note.line().endswith(": Opens a few times after 7 (held on 2 days, went wrong on 1)")
    # Writing the same note again is it holding again, and it picks up any new subject.
    assert book.write("opens a few times after 7", ["Kitchen"], NOW, DAY3) is None
    assert note.held == 3 and note.subjects == ["Back Door", "weekday mornings", "Kitchen"]
    # A note with nothing to say or nothing to hang off isn't kept.
    assert book.write("", ["Hall"], NOW, DAY1) is None and book.write("A thought", [], NOW, DAY1) is None
    assert Notebook.from_dict(book.to_dict()).to_dict() == book.to_dict()


def test_a_full_subject_makes_room_by_dropping_its_least_proven_note() -> None:
    book = Notebook()
    for n in range(MAX_PER_SUBJECT):
        book.write(f"Note {n}", ["Hall"], NOW + n, DAY1)
    book.agree({"n1"}, DAY2)  # the oldest has proved itself; n2 is now the weakest
    other = book.write("About the kitchen", ["Kitchen"], NOW, DAY1)
    new = book.write("One more", ["Hall"], NOW + 100, DAY2)
    under = book.pages(["Hall"])
    assert len(under) == MAX_PER_SUBJECT and new in under and under[0].id == "n1"
    assert book.find("n2") is None and other in book.notes


def test_notes_that_never_prove_themselves_or_keep_going_wrong_are_dropped() -> None:
    book = Notebook()
    book.write("Never seen again", ["Hall"], NOW, DAY1)
    proven = book.write("Seen twice", ["Hall"], NOW, DAY1)
    wrong = book.write("Keeps going wrong", ["Hall"], NOW, DAY1)
    book.agree({proven.id, wrong.id}, DAY2)
    for day in (DAY1, DAY2, DAY3):
        book.disagree({wrong.id}, day)
    assert book.tidy(NOW + 86400) == [wrong]
    assert [n.text for n in book.tidy(NOW + (UNPROVEN_DAYS + 1) * 86400)] == ["Never seen again"]
    assert book.notes == [proven]


def test_a_struck_note_is_gone_and_is_not_written_back() -> None:
    book = Notebook()
    book.write("The cat opens the back door", ["Back Door"], NOW, DAY1)
    keep = book.write("Quiet after ten", ["weekday nights"], NOW, DAY1)
    assert book.strike("n9") is None
    assert book.strike("n1").text == "The cat opens the back door"
    assert book.struck_about(["Back Door", "Hall"]) == ["The cat opens the back door"]
    assert book.struck_about(["Hall"]) == []
    assert book.write("the cat opens the  back door", ["Back Door"], NOW, DAY2) is None
    assert book.notes == [keep]
    # From Configure: every note whose number is no longer there is struck.
    third = book.write("A third", ["Hall"], NOW, DAY1)
    assert book.keep_only({third.id}) == [keep] and book.notes == [third]


# --- reading its answer -------------------------------------------------------

SUBJECTS = ["Back Door", "Kitchen", "Yard", "weekday mornings"]


def test_a_note_is_filed_under_the_subjects_named_or_the_ones_its_words_mention() -> None:
    by_plain = {s.lower(): s for s in SUBJECTS}
    assert file_note("Back Door, weekday mornings: usually opens a few times after 7", by_plain) == (
        "usually opens a few times after 7",
        ["Back Door", "weekday mornings"],
    )
    # A subject that isn't on the list is dropped; the rest stand.
    assert file_note("back door; the cat: lets itself out", by_plain) == ("lets itself out", ["Back Door"])
    # No subjects named: the ones its own words mention.
    assert file_note("The Kitchen is busy before school.", by_plain) == (
        "The Kitchen is busy before school.",
        ["Kitchen"],
    )
    assert file_note("Note: the back door sticks", by_plain) == ("Note: the back door sticks", ["Back Door"])
    # Filed under nothing, or a diary entry with a clock time in it: not kept.
    assert file_note("Everything seems fine", by_plain) is None
    assert file_note("Back Door: opened at 16:47 today", by_plain) is None


def test_the_answer_is_checked_before_anything_is_kept() -> None:
    raw = {
        "verdict": "Advise",
        "headline": "Back door opened with nobody seen inside. " + "word " * 30,
        "reason": "No movement  in the kitchen first.",
        "about": ["back door", "The Moon"],
        "notes": ["Back Door: n" + str(n) for n in range(5)],
        "agree": ["n1", "[n2] and n7", "n3"],
        "disagree": "n3, N4",
    }
    answer = read_answer(raw, SUBJECTS, {"n1", "n2", "n3", "n4"})
    assert answer.verdict == "advise" and answer.headline.endswith("...") and len(answer.headline.split()) == 25
    assert answer.reason == "No movement in the kitchen first." and answer.about == ["Back Door"]
    assert len(answer.notes) == MAX_NEW_NOTES
    # Only notes the model was shown, and a note the model both agreed and disagreed with counts for neither.
    assert answer.agree == {"n1", "n2"} and answer.disagree == {"n4"}
    quiet = read_answer({"verdict": "ignore", "reason": "Ordinary."}, SUBJECTS, set())
    assert quiet.verdict == "ignore" and quiet.headline == "" and quiet.notes == []
    assert read_answer({"verdict": "panic", "headline": "x"}, SUBJECTS, set()) is None
    assert read_answer({"verdict": "alert", "headline": " "}, SUBJECTS, set()) is None
    assert read_answer("nothing", SUBJECTS, set()) is None


# --- the brief ----------------------------------------------------------------


def test_the_brief_lays_out_the_look_with_its_facts_the_pages_and_the_subjects() -> None:
    digest = build_digest(
        [Seen(_door(ago=60), ["Back Door leads outside: Kitchen to Yard."]), Seen(_motion("Hall"), rarity=0.9)], _clock
    )
    brief = build_brief(
        persona="Dry.",
        house_notes="A cat lives here.",
        guidance=["The school run leaves at 8."],
        context={"local time": "Monday 08:05"},
        digest=digest,
        minutes=5.2,
        before=["t+-400 Hall Motion in Hall: detected"],
        pages=["[n1] Back Door: Opens a few times after 7 (held on 4 days)"],
        struck=["The cat opens the back door"],
        raised=['07:40:00 log: "Gate left open."'],
        subjects=SUBJECTS,
    )
    assert "## What happened since your last look (5 min ago), oldest first" in brief
    assert "- t+-60 Back Door in Kitchen: opened\n    * Back Door leads outside: Kitchen to Yard." in brief
    assert "- Not listed: 1 changes that are usual for this time of day (Hall Motion 1)." in brief
    assert "## Your notebook: the pages about what happened\n- [n1] Back Door: Opens a few times after 7" in brief
    assert "do not write these again)\n- The cat opens the back door" in brief
    assert "- Back Door\n- Kitchen\n- Yard\n- weekday mornings" in brief
    assert "A cat lives here." in brief and "The school run leaves at 8." in brief and "Gate left open." in brief
    assert set(structure()) == {"verdict", "headline", "reason", "about", "notes", "agree", "disagree"}


# --- end to end ---------------------------------------------------------------

DOOR = {"device_class": "door"}
MOTION = {"device_class": "motion"}


async def _house(hass: HomeAssistant, answers: list[dict], asks: list[ServiceCall], options=None) -> MockConfigEntry:
    """A made-up house with a layout, a motion sensor in the kitchen, and a model that answers from a list."""

    async def fake_generate(call: ServiceCall):
        asks.append(call)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if answer is None:
            raise TimeoutError
        return {"data": answer}

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    hass.states.async_set("person.a", "home")
    areas, registry = ar.async_get(hass), er.async_get(hass)
    kitchen, _landing = areas.async_create("Kitchen"), areas.async_create("Landing")
    motion = registry.async_get_or_create("binary_sensor", "test", "km", suggested_object_id="kitchen_motion")
    registry.async_update_entity(motion.entity_id, area_id=kitchen.id)
    hass.states.async_set(motion.entity_id, "off", MOTION | {"friendly_name": "Kitchen Motion"})
    for entity_id, name in ENTITIES:
        hass.states.async_set(entity_id, "off", DOOR | {"friendly_name": name})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="House Watch",
        data={},
        options={"ai_task_entity": "ai_task.test", CONF_LAYOUT: LAYOUT} | (options or {}),
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None),
        patch("custom_components.house_watch.watcher.learn_power_history", return_value=None),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entry.runtime_data.switches["patrol"] = True
    return entry


async def _open(hass: HomeAssistant, entity_id: str, name: str, state: str = "on", kind: dict = DOOR) -> None:
    hass.states.async_set(entity_id, state, kind | {"friendly_name": name})
    await hass.async_block_till_done()


async def _look(hass: HomeAssistant, w) -> None:
    """Run the patrol the way the timer and the worker would."""
    w.patrol.tick(dt_util.now().replace(minute=0))
    queued = [w.jobs.queue.get_nowait() for _ in range(w.jobs.depth())]
    job = next((j for j in queued if j.kind == "patrol"), None)
    assert job is not None, "the patrol queued nothing"
    await w._run_job(job)
    await hass.async_block_till_done()


ORDINARY = {"verdict": "ignore", "reason": "Ordinary."}


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_model_reads_everything_writes_a_note_and_is_handed_it_back(hass: HomeAssistant, freezer) -> None:
    asks: list[ServiceCall] = []
    first = {
        "verdict": "advise",
        "headline": "Deck door opened and nobody could have been seen inside.",
        "reason": "The deck is off the ground.",
        "about": ["Deck Door"],
        "notes": ["Back Door, Kitchen: someone is usually seen in the kitchen before it opens", "Just a feeling"],
    }
    entry = await _house(hass, [first, ORDINARY | {"agree": ["n1"]}, ORDINARY], asks)
    w = entry.runtime_data
    w.switches["shadow_mode"], w.switches["speak"] = False, True  # even live, a patrol is never sent

    # Nothing has happened yet: the timer queues nothing.
    w.patrol.tick(dt_util.now().replace(minute=0))
    assert w.jobs.depth() == 0

    freezer.tick(timedelta(seconds=30))
    await _open(hass, "binary_sensor.kitchen_motion", "Kitchen Motion", kind=MOTION)
    await _open(hass, "binary_sensor.back_door", "Back Door")
    await _open(hass, "binary_sensor.deck_door", "Deck Door")
    w.batcher.pending.clear()  # the detectors' own candidates aren't what this test is about
    w.patrol.tick(dt_util.now().replace(minute=3))  # not on the interval
    assert w.jobs.depth() == 0
    await _look(hass, w)

    brief = asks[-1].data["instructions"]
    assert asks[-1].data["task_name"] == "House Watch patrol"
    assert "Back Door: opened\n    * Back Door leads outside: Kitchen to Yard. Cameras that see Yard: Yard." in brief
    assert "    * Movement was seen in Kitchen 0 s before it opened." in brief
    assert "    * Deck Door leads outside: Landing to Deck, which is off the ground." in brief
    assert "    * Landing has no motion sensor, so nobody would have been seen inside before it opened." in brief
    assert "## Inside" not in brief  # the layout text itself is never sent
    for subject in ("- Back Door", "- Kitchen", "- Yard", "- Deck Door", "- Landing", "- Deck"):
        assert subject + "\n" in brief

    # The note that names real subjects is kept; the one that hangs off nothing is not.
    assert [(n.id, n.text, n.subjects) for n in w.notebook] == [
        ("n1", "someone is usually seen in the kitchen before it opens", ["Back Door", "Kitchen"])
    ]
    look = w.patrols[-1]
    assert look["verdict"] == "advise" and look["about"] == ["Deck Door"] and len(look["read"]) == 3
    assert look["wrote"] == ["[n1] someone is usually seen in the kitchen before it opens (Back Door, Kitchen)"]
    # What the model raised is recorded as a finding, and sent to nobody.
    finding = w.records[-1]
    assert finding.source == "patrol" and finding.shadow and finding.entity_ids == ["binary_sensor.deck_door"]
    assert finding.delivery == {"reason": "patrol: recorded only, never sent"} and w.open_advisories() == []
    assert hass.states.get("sensor.house_watch_last_patrol").state == first["headline"]
    assert hass.states.get("sensor.house_watch_notebook").state == "1"

    # The next day the back door opens again: its page about it is handed back, and agreeing counts a day.
    freezer.tick(timedelta(days=1))
    await _open(hass, "binary_sensor.back_door", "Back Door", "off")
    await _open(hass, "binary_sensor.back_door", "Back Door")
    w.batcher.pending.clear()
    await _look(hass, w)
    brief = asks[-1].data["instructions"]
    assert "- [n1] Back Door, Kitchen: someone is usually seen in the kitchen before it opens (new, not" in brief
    assert "## The look before this one" in brief and "Deck Door" not in brief.split("## What happened")[1]
    assert w.notebook[0].held == 2 and w.patrols[-1]["agreed"] == ["n1"]
    assert hass.states.get("sensor.house_watch_last_patrol").state == "Nothing to report"
    assert len([r for r in w.records if r.source == "patrol"]) == 1  # an ordinary look leaves no finding

    # A look already waiting its turn isn't queued twice; one that never ran is queued again in time.
    freezer.tick(timedelta(seconds=30))
    await _open(hass, "binary_sensor.study_door", "Study Door")
    for _ in range(w.jobs.depth()):
        w.jobs.queue.get_nowait()
    w.patrol.tick(dt_util.now().replace(minute=0))
    w.patrol.tick(dt_util.now().replace(minute=0))
    assert [job.kind for job in w.jobs.queue._queue].count("patrol") == 1
    w.jobs.queue.get_nowait()
    freezer.tick(timedelta(minutes=11))
    w.patrol.tick(dt_util.now().replace(minute=0))
    assert w.jobs.depth() == 1 and w.jobs.queue.get_nowait().kind == "patrol"
    # Switched off, the timer queues nothing.
    w.switches["patrol"] = False
    freezer.tick(timedelta(minutes=11))
    w.patrol.tick(dt_util.now().replace(minute=0))
    assert w.jobs.depth() == 0


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_look_with_no_answer_is_shown_again_and_a_bad_answer_is_dropped(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []
    entry = await _house(hass, [None, {"verdict": "nonsense"}, ORDINARY], asks)
    w = entry.runtime_data
    await _open(hass, "binary_sensor.back_door", "Back Door")
    w.batcher.pending.clear()
    await _look(hass, w)
    assert len(asks) == 1 and not w.patrols
    assert w.llm_available is not False  # a patrol that fails says nothing about the main model
    # The same door is still there for the next look; an unusable answer is dropped and the look moves on.
    await _look(hass, w)
    assert "Back Door: opened" in asks[-1].data["instructions"] and not w.patrols
    w.patrol.tick(dt_util.now().replace(minute=0))
    assert w.jobs.depth() == 0


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_household_can_read_the_notebook_and_strike_notes(hass: HomeAssistant) -> None:
    entry = await _house(hass, [ORDINARY], [])
    w = entry.runtime_data
    book = w.memory.notebook
    book.write("Opens a few times after 7", ["Back Door", "weekday mornings"], time.time(), DAY1)
    book.write("Quiet after ten", ["weekday nights"], time.time(), DAY1)
    book.write("The cat sits on the deck", ["Deck"], time.time(), DAY1)
    book.agree({"n2"}, DAY2)

    got = await hass.services.async_call(DOMAIN, "get_notebook", {}, blocking=True, return_response=True)
    assert [note["id"] for note in got["notes"]] == ["n2", "n3", "n1"] and got["looks"] == []

    # Configure > Notebook lists every note; deleting a line strikes it.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "notebook"})
    assert flow["description_placeholders"] == {"count": "3"}
    shown = flow["data_schema"].schema
    listed = next(key.description["suggested_value"] for key in shown)
    assert listed.splitlines()[0] == "n2: Quiet after ten [weekday nights] (held on 2 days)"
    kept = "\n".join(line for line in listed.splitlines() if not line.startswith("n3:"))
    await hass.config_entries.options.async_configure(flow["flow_id"], {"notebook": kept})
    await hass.async_block_till_done()
    assert [note.id for note in w.notebook] == ["n2", "n1"]
    assert book.struck == [{"text": "The cat sits on the deck", "subjects": ["Deck"]}]

    await hass.services.async_call(DOMAIN, "strike_note", {"note_id": "N1"}, blocking=True)
    assert [note.id for note in w.notebook] == ["n2"]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "strike_note", {"note_id": "n1"}, blocking=True)

    # The notebook and the patrol log come back after a restart.
    w.patrols.append({"ts": time.time(), "verdict": "ignore", "headline": "", "reason": "Ordinary."})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    again = entry.runtime_data
    assert [note.id for note in again.notebook] == ["n2"] and len(again.patrols) == 1
    assert again.memory.notebook.struck_about(["Deck"]) == ["The cat sits on the deck"]
