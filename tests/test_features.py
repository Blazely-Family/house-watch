"""Pure tests for routing, personality and vision."""

import random

from custom_components.house_watch.deliver.escalation import needs_escalation
from custom_components.house_watch.deliver.panels import Panel, choose_panels
from custom_components.house_watch.deliver.phones import Phone, choose_phones
from custom_components.house_watch.deliver.talk_back import talkback_line
from custom_components.house_watch.models import Observation
from custom_components.house_watch.personality.phrase_bank import PhraseBank, clean_line, fill, tier_for
from custom_components.house_watch.vision.cameras import wants_vision
from custom_components.house_watch.vision.prompt import validate_vision

PANELS = [
    Panel("media_player.kitchen", "kitchen"),
    Panel("media_player.office", "office"),
    Panel("media_player.bedroom", "bedroom", sleeping=True),
]


def test_day_alert_goes_where_motion_was():
    targets, why = choose_panels(
        PANELS, last_motion={"office": 990.0, "kitchen": 500.0}, now=1000.0, profile="home", escalated=False
    )
    assert targets == ["media_player.office"] and "motion" in why


def test_stale_motion_means_every_awake_panel():
    targets, _ = choose_panels(PANELS, last_motion={"office": 0.0}, now=10_000.0, profile="home", escalated=False)
    assert targets == ["media_player.kitchen", "media_player.office"]


def test_night_keeps_bedrooms_quiet_until_escalated():
    first, _ = choose_panels(PANELS, last_motion={}, now=1.0, profile="night", escalated=False)
    assert "media_player.bedroom" not in first
    later, _ = choose_panels(PANELS, last_motion={}, now=1.0, profile="night", escalated=True)
    assert "media_player.bedroom" in later
    assert needs_escalation(
        "alert", "night", first_panels=first, all_panels=later, first_phones=["a", "b"], all_phones=["a", "b"]
    )


def test_away_never_uses_panels():
    assert choose_panels(PANELS, last_motion={}, now=1.0, profile="away", escalated=True)[0] == []


def test_person_who_caused_it_is_told_first():
    phones = [Phone("mobile_app_a", "person.a"), Phone("mobile_app_b", "person.b")]
    first, _ = choose_phones(phones, profile="home", severity="alert", actor_people={"person.a"}, escalated=False)
    assert first == ["mobile_app_a"]
    later, _ = choose_phones(phones, profile="home", severity="alert", actor_people={"person.a"}, escalated=True)
    assert later == ["mobile_app_a", "mobile_app_b"]
    away, _ = choose_phones(phones, profile="away", severity="alert", actor_people={"person.a"}, escalated=False)
    assert away == ["mobile_app_a", "mobile_app_b"]


def test_phrase_lines_are_checked():
    assert clean_line("{name} is still open. Again.", {"name"})
    assert clean_line("The door is open.", {"name"}) is None  # missing the fact slot
    assert clean_line("{name} is open, you idiot.", {"name"}) is None  # not family safe
    assert clean_line("{name} {where} is open.", {"name"}) is None  # unknown slot
    assert clean_line("{name} " + "word " * 25, {"name"}) is None  # too long


def test_bank_avoids_repeats_and_fills_facts():
    bank = PhraseBank()
    kept = bank.set_lines("r1", "first", ["{name} is open.", "{name}: open for {minutes} min.", "bad"], {"name"})
    assert kept == 2
    rng = random.Random(1)
    a = bank.pick("r1", "first", rng)
    b = bank.pick("r1", "first", rng)
    assert a != b
    assert fill("{name}: open for {minutes} min.", name="Gate", minutes=7.9, state="on", count=2) == (
        "Gate: open for 7 min."
    )
    assert bank.pick("r1", "repeat", rng) is not None  # falls back to the first tier
    assert tier_for(1) == "first" and tier_for(4) == "repeat"
    restored = PhraseBank.from_dict(bank.to_dict())
    assert restored.lines == bank.lines


def test_vision_answer_is_cleaned_and_talkback_is_fixed():
    seen = validate_vision(
        {"description": "One person in a white hoodie at the gate.", "people": "1", "look": "white hoodie {x}"}
    )
    assert seen and seen["people"] == 1 and seen["look"] == "white hoodie x"
    assert validate_vision({"description": ""}) is None
    line = talkback_line("", seen)
    assert "you in the white hoodie" in line and "camera" in line
    assert "{" not in talkback_line("Hi{bogus}", seen)


def test_what_calls_for_a_look():
    person = Observation(1.0, "binary_sensor.drive_person", "binary_sensor", "Drive person", "off", "on", "occupancy")
    car = Observation(1.0, "event.drive_vehicle", "event", "Drive vehicle", None, "vehicle")
    door = Observation(1.0, "binary_sensor.front_door", "binary_sensor", "Front door", "off", "on", "door")
    assert wants_vision(person) == "person"
    assert wants_vision(car) == "vehicle"
    assert wants_vision(door) is None
