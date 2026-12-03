"""The layout stage: the text becomes a map, the map finds the ways, the ways become sentences.

The house here is made up: a hall with a kitchen, a study and a landing
upstairs, a porch and a yard outside, and a shed across the yard.
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import llm
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_watch.const import CONF_LAYOUT, DOMAIN
from custom_components.house_watch.detect import heard_glass
from custom_components.house_watch.detect.glass import glass_facts
from custom_components.house_watch.detect.moment import Moment
from custom_components.house_watch.detect.route import route_facts
from custom_components.house_watch.layout.glass import glass_at, glass_lines
from custom_components.house_watch.layout.match import make_plan
from custom_components.house_watch.layout.read_layout import read_layout
from custom_components.house_watch.layout.sentence import Opened, route_lines, where_line
from custom_components.house_watch.layout.ways import way_in, way_that_fits, ways_between
from custom_components.house_watch.lookup.route import find_way
from custom_components.house_watch.models import Observation

LAYOUT = """\
# A made-up house
Notes for people go anywhere and are left alone.

## Inside
Hall (3 x 2) - the middle of the house
  n: Kitchen (open)
  e: Study (door) [Study Door]
  s: Porch, front door [Front Door]
  up: Landing
  The stairs are steep: mind the cat.
  w: Pantry (door)

Kitchen
  w: Yard, back door [Back Door]
  n: window, onto the Yard [Kitchen Window]

Study
  e: window
  s: window, fixed, onto the Porch

Landing
  n: Bedroom (door) [binary_sensor.bedroom_door]
  w: Deck (glass) [Deck Door]

Bedroom
  n: window, off the ground [Bedroom Window]

Shed
  s: Yard, shed door [Shed Door], [cover.shed_roller]

## Outside
Porch
  w: Yard (open)
  Camera: Porch (over the front door)

Yard - behind the house
  Camera: Yard, on the fence [Yard Glass break]
  Camera: Back Lawn

Deck - off the ground, over the porch
  e: Landing (glass)
"""

# The same house with two more cameras that listen: one on the deck, one out on the street.
LISTENING = (
    LAYOUT
    + """  Camera: Deck [Deck Glass break]

Street
  n: Porch (gate)
  Camera: Gate [binary_sensor.gate_glass_break]
"""
)

ENTITIES = [
    ("binary_sensor.study_door", "Study Door"),
    ("binary_sensor.front_door", "Front door"),
    ("binary_sensor.back_door", "Back Door"),
    ("binary_sensor.kitchen_window", "Kitchen Window"),
    ("binary_sensor.bedroom_door", "Door to the bedroom"),
    ("binary_sensor.deck_door", "Deck Door"),
    ("cover.deck_door_blind", "Deck Door"),
    ("cover.shed_door", "Shed door"),
    ("cover.shed_roller", "Shed roller"),
    ("binary_sensor.yard_glass_break", "Yard Glass break"),
    ("binary_sensor.deck_glass_break", "Deck Glass break"),
    ("binary_sensor.gate_glass_break", "Gate Glass break detected"),
]


@pytest.fixture(name="layout")
def layout_fixture():
    return read_layout(LAYOUT)


# --- the nodes, with no Home Assistant ---------------------------------------


def test_the_text_becomes_places_ways_and_sensors(layout) -> None:
    assert list(layout.ways) == ["Hall", "Kitchen", "Study", "Landing", "Bedroom", "Shed", "Porch", "Yard", "Deck"]
    assert layout.outside == {"Porch", "Yard", "Deck"} and layout.raised == {"Deck"}
    assert layout.ground() == ["Porch", "Yard"]
    assert layout.ways["Hall"] == {"Kitchen": None, "Study": "Study Door", "Porch": "Front Door", "Landing": None}
    assert layout.ways["Yard"] == {
        "Kitchen": "Back Door",
        "Shed": "Shed Door",
        "Porch": None,
    }  # written once, both ways
    assert layout.stairs == {frozenset(("Hall", "Landing"))}
    assert layout.cameras == {"Porch": ["Porch"], "Yard": ["Yard", "Back Lawn"]}
    assert [(w.sensor, w.reachable) for w in layout.windows["Kitchen"]] == [("Kitchen Window", True)]
    assert [(w.sensor, w.reachable) for w in layout.windows["Bedroom"]] == [("Bedroom Window", False)]
    assert layout.unread == ["Hall: w: Pantry (door)"]  # the note in a sentence is left alone; this isn't
    assert layout.doors()["Back Door"] == ("Kitchen", "Yard")
    assert read_layout("").ways == {} and read_layout("Just a sentence.\n").ways == {}


def test_every_sensible_way_is_listed_and_the_inside_one_comes_first(layout) -> None:
    inside, outside = ways_between(layout, "Back Door", "Front Door")
    assert inside.places == ["Kitchen", "Hall"] and inside.inside and not inside.sensors
    assert outside.places == ["Yard", "Porch"] and not outside.inside
    upstairs = ways_between(layout, "Study Door", "binary_sensor.bedroom_door")[0]
    assert upstairs.places == ["Hall", "Landing"] and upstairs.stairs
    assert ways_between(layout, "Back Door", "Back Door") == [] and ways_between(layout, "Back Door", "Nope") == []


def test_a_walk_fits_only_through_doors_that_opened_or_stand_open(layout) -> None:
    # From the study to the shed you must leave the house: by the back door or the front door.
    assert way_that_fits(layout, "Study Door", "Shed Door", set()) is None
    by_back = way_that_fits(layout, "Study Door", "Shed Door", {"Back Door"})
    assert by_back.places == ["Hall", "Kitchen", "Yard"] and by_back.sensors == ["Back Door"]
    assert way_that_fits(layout, "Back Door", "Shed Door", set()).places == ["Yard"]


def test_the_way_in_from_outside_names_the_doors_and_windows_to_come_through(layout) -> None:
    study = way_in(layout, "Study Door")
    assert not study.perimeter and sorted(study.doors) == ["Back Door", "Front Door"]
    assert study.windows == ["Study"] and study.free is None  # its own unsensored window is a way in
    bedroom = way_in(layout, "binary_sensor.bedroom_door")
    # The deck is off the ground and the bedroom window too, so neither is a way in.
    assert sorted(bedroom.doors) == ["Back Door", "Front Door"] and bedroom.windows == []
    assert way_in(layout, "Front Door").perimeter and way_in(layout, "Nope") is None
    # A window with a sensor is a way in too: worth a word only when it opens.
    assert way_in(layout, "Study Door").watched_windows == ["Kitchen Window"]
    assert route_lines(layout, "Study Door", [Opened("Kitchen Window", 20)], set(), 300)[1].endswith(
        "Kitchen Window opened 20 s earlier."
    )


def test_sensor_names_are_tied_to_entities_by_name_or_id(layout) -> None:
    plan = make_plan(layout, ENTITIES)
    assert plan.entity_of["Front Door"] == "binary_sensor.front_door"  # case doesn't matter
    assert plan.entity_of["binary_sensor.bedroom_door"] == "binary_sensor.bedroom_door"
    assert plan.called["binary_sensor.bedroom_door"] == "Door to the bedroom"
    assert plan.label_of["cover.shed_door"] == "Shed Door"
    # A door's second sensor is the same door, and the door keeps the first one's name.
    assert layout.also == {"cover.shed_roller": "Shed Door"}
    assert plan.label_of["cover.shed_roller"] == "Shed Door" and plan.called["Shed Door"] == "Shed door"
    assert plan.shared == ["Deck Door"]  # two entities answer to it: write the entity id
    assert plan.missing == ["Bedroom Window"]
    assert not plan.empty and make_plan(read_layout(""), ENTITIES).empty


def test_the_sentences_say_where_the_door_is_and_whether_a_walk_fits(layout) -> None:
    assert where_line(layout, "Back Door") == (
        "Back Door leads outside: Kitchen to Yard. Cameras that see Yard: Yard and Back Lawn."
    )
    assert where_line(layout, "Deck Door") == "Deck Door leads outside: Landing to Deck, which is off the ground."
    assert where_line(layout, "Bedroom Window") == "Bedroom Window is a window in Bedroom, off the ground."
    assert where_line(layout, "Nope") is None

    # The back door, then the study door: the same person walking through the kitchen and hall.
    assert route_lines(layout, "Study Door", [Opened("Back Door", 40)], set(), 300) == [
        "Study Door is an inside door, between Hall and Study.",
        "A walk from Back Door (opened 40 s earlier) to here fits: through Kitchen and Hall, staying inside.",
    ]
    # The study door, then the shed door with nothing between: nobody walked that.
    lines = route_lines(layout, "Shed Door", [Opened("Study Door", 200)], set(), 300)
    assert lines == [
        "Shed Door leads outside: Shed to Yard. Cameras that see Yard: Yard and Back Lawn.",
        "No walk from Study Door (3 min earlier) to here fits: every way needs another sensored door that "
        "stayed shut (the easiest needs Back Door).",
    ]
    # ...unless the back door is standing open, or opened in between.
    for earlier, standing in (
        ([Opened("Study Door", 200)], {"Back Door"}),
        ([Opened("Back Door", 30), Opened("Study Door", 200)], set()),
    ):
        fits = route_lines(layout, "Shed Door", earlier, standing, 300)[1]
        assert fits.startswith("A walk from Back Door") or "by way of Back Door" in fits
    # An inside door with nothing before it: how would someone outside have got here?
    assert route_lines(layout, "binary_sensor.bedroom_door", [], set(), 300, {"Front Door": "Front door"}) == [
        "binary_sensor.bedroom_door is an inside door, between Landing and Bedroom.",
        "From outside, it can only be reached through Front door or Back Door. "
        "None of those doors opened in the last 5 min.",
    ]
    assert route_lines(layout, "Study Door", [], {"Front Door"}, 300)[1] == (
        "From outside, it can only be reached through Front Door or Back Door or an unsensored window in Study. "
        "Front Door is standing open."
    )


def test_an_opening_is_matched_to_the_layout_through_its_entity(layout) -> None:
    plan = make_plan(layout, ENTITIES)
    now = time.time()

    def opened(entity_id: str, ago: float, new: str = "on", old: str = "off", cls: str = "door") -> Observation:
        return Observation(now - ago, entity_id, entity_id.split(".")[0], "x", old, new, device_class=cls)

    back, study = opened("binary_sensor.back_door", 40), opened("binary_sensor.study_door", 0)
    lamp = Observation(now - 5, "light.hall", "light", "Hall light", "off", "on")
    facts = route_facts(study, [back, lamp, study], plan, 300, lambda entity_id: False)
    assert facts[1] == (
        "A walk from Back Door (opened 40 s earlier) to here fits: through Kitchen and Hall, staying inside."
    )
    # Too long ago to count, closing, not in the layout, or already open: nothing to say, or no walk.
    assert len(route_facts(study, [opened("binary_sensor.back_door", 400), study], plan, 300, lambda e: False)) == 2
    assert "From outside" in route_facts(study, [study], plan, 300, lambda e: False)[1]
    assert route_facts(opened("binary_sensor.study_door", 0, "off", "on"), [], plan, 300, lambda e: False) == []
    assert route_facts(opened("binary_sensor.other", 0), [], plan, 300, lambda e: False) == []
    shed = opened("cover.shed_door", 0, "open", "opening", "garage")
    assert route_facts(shed, [], plan, 300, lambda e: False) == []
    # A door standing open counts as a way through.
    shed = opened("cover.shed_door", 0, "opening", "closed", "garage")
    held = route_facts(shed, [opened("binary_sensor.study_door", 100), shed], plan, 300, lambda e: "back_door" in e)
    assert held[1].endswith("through Hall, Kitchen and Yard, going outside, by way of Back Door.")
    # The same door's other sensor opening first is not somebody walking from another door.
    roller = opened("cover.shed_roller", 2, "opening", "closed", "garage")
    assert len(route_facts(shed, [roller, shed], plan, 300, lambda e: "shed" in e)) == 1
    assert route_facts(study, [back, study], make_plan(read_layout(""), ENTITIES), 300, lambda e: False) == []


def test_glass_is_doors_marked_glass_and_windows_in_or_facing_a_place() -> None:
    layout = read_layout(LISTENING)
    assert layout.glass == {frozenset(("Landing", "Deck"))}
    assert layout.hears == {
        "Yard Glass break": "Yard",
        "Deck Glass break": "Deck",
        "binary_sensor.gate_glass_break": "Gate",
    }
    assert layout.cameras["Yard"] == ["Yard", "Back Lawn"] and layout.seen_by("Gate") == ["Street"]
    study = layout.windows["Study"]
    assert [(w.opens, w.onto) for w in study] == [(True, None), (False, "Porch")]
    # A fixed pane is glass but not a way in: the Study is still reached by its other window only.
    assert way_in(layout, "Study Door").windows == ["Study"]
    fixed_only = read_layout(LISTENING.replace("  e: window\n", ""))
    assert way_in(fixed_only, "Study Door").windows == []
    assert [(p.room, p.sensor, p.door, p.opens) for p in glass_at(layout, ["Yard"])] == [
        ("Kitchen", "Kitchen Window", False, True)
    ]
    assert [(p.room, p.sensor, p.door) for p in glass_at(layout, ["Deck"])] == [("Landing", "Deck Door", True)]
    # Inside a room: its own windows, whatever they face.
    assert [p.opens for p in glass_at(layout, ["Study"])] == [True, False]


def test_the_sentences_say_which_glass_a_camera_could_have_heard() -> None:
    layout = read_layout(LISTENING)
    assert glass_lines(layout, "Yard Glass break", {}, set(), 300) == [
        "It was heard by the Yard camera, which sees Yard.",
        "Door and window glass there: Kitchen Window.",
        "None of those with a sensor opened in the last 5 min; "
        "a sensor shows a door or window opening, not its glass breaking.",
    ]
    assert glass_lines(layout, "Yard Glass break", {"Kitchen Window": 20}, set(), 300)[2] == (
        "Kitchen Window opened 20 s earlier."
    )
    assert glass_lines(layout, "Deck Glass break", {}, {"Deck Door"}, 300, {"Deck Door": "Deck slider"})[1:] == [
        "Door and window glass there: Deck slider.",
        "Deck slider is standing open.",
    ]
    assert glass_lines(layout, "binary_sensor.gate_glass_break", {}, set(), 300) == [
        "It was heard by the Gate camera, which sees Street.",
        "No door or window glass in the layout is there.",
    ]
    assert glass_lines(layout, "Back Door", {}, set(), 300) == []
    # Glass with no sensor is named by its room, and nothing is said about what opened.
    porch = read_layout(LISTENING.replace("Camera: Porch (over the front door)", "Camera: Porch [Porch Glass break]"))
    assert glass_lines(porch, "Porch Glass break", {}, set(), 300)[1:] == [
        "Door and window glass there: a fixed pane in Study."
    ]
    many = read_layout(LISTENING.replace("  e: window\n", "  e: window, onto the Yard\n" * 7))
    assert glass_lines(many, "Yard Glass break", {}, set(), 300)[1].endswith("with no sensor and 2 more.")


def test_a_glass_break_is_matched_to_the_layout_through_its_entity() -> None:
    plan = make_plan(read_layout(LISTENING), ENTITIES)
    now = time.time()

    def seen(entity_id: str, ago: float, new: str = "on", old: str = "off", cls: str | None = None) -> Observation:
        return Observation(now - ago, entity_id, entity_id.split(".")[0], "x", old, new, device_class=cls)

    heard = seen("binary_sensor.yard_glass_break", 0)
    window = seen("binary_sensor.kitchen_window", 30, cls="window")
    facts = glass_facts(heard, [window, heard], plan, 300, lambda e: False)
    assert facts[0] == "It was heard by the Yard camera, which sees Yard."
    assert facts[2] == "Kitchen Window opened 30 s earlier."
    assert (
        "None of those"
        in glass_facts(heard, [seen("binary_sensor.kitchen_window", 400), heard], plan, 300, lambda e: False)[2]
    )
    assert glass_facts(heard, [heard], plan, 300, lambda e: "kitchen_window" in e)[2] == (
        "Kitchen Window is standing open."
    )
    # By entity id on the Camera line; clearing, a door, or a house with no layout: nothing to say.
    assert len(glass_facts(seen("binary_sensor.gate_glass_break", 0), [], plan, 300, lambda e: False)) == 2
    assert glass_facts(seen("binary_sensor.yard_glass_break", 0, "off", "on"), [], plan, 300, lambda e: False) == []
    assert glass_facts(seen("binary_sensor.back_door", 0, cls="door"), [], plan, 300, lambda e: False) == []
    assert glass_facts(heard, [], make_plan(read_layout(""), ENTITIES), 300, lambda e: False) == []
    # A glass-break sensor is not a door: it never counts as a walk or a way through.
    assert route_facts(heard, [heard], plan, 300, lambda e: False) == []
    # Heard glass is always a reason to judge, however little history there is.
    assert heard_glass.detect(Moment(heard, "Home", heard_glass=True)) == "a camera heard glass break"
    assert heard_glass.detect(Moment(heard, "Home")) is None


def test_chat_can_ask_for_the_ways_between_two_places(layout) -> None:
    plan = make_plan(layout, ENTITIES)
    got = find_way(plan, "study", "shed")
    assert got["from"] == "Study" and got["to"] == "Shed"
    assert got["ways"][0] == {
        "through": ["Study", "Hall", "Kitchen", "Yard", "Shed"],
        "sensored_doors_on_the_way": ["Study Door", "Back Door", "Shed door"],
        "stays_inside": False,
        "uses_stairs": False,
    }
    assert len(got["ways"]) > 1  # and by the front door
    by_door = find_way(plan, "binary_sensor.back_door", "Door to the bedroom")
    assert by_door["ways"][0]["through"] == ["Kitchen", "Hall", "Landing"] and by_door["ways"][0]["uses_stairs"]
    hall = find_way(plan, "Hall")
    assert {"place": "Study", "door_sensor": "Study Door"} in hall["leads_to"] and not hall["outside"]
    door = find_way(plan, "Study Door")
    assert door["where"] == "Study Door is an inside door, between Hall and Study."
    assert sorted(door["from_outside_first_open_one_of"]) == ["Back Door", "Front door"]
    lost = find_way(plan, "Ballroom", "Hall")
    assert "Ballroom" in lost["error"] and "Hall" in lost["places"] and "Front door" in lost["doors"]
    assert "more" not in find_way(plan, "door", "Hall").get("error", "x") and "error" in find_way(plan, "door", "Hall")
    assert "error" in find_way(make_plan(read_layout(""), []), "Hall", "Shed")


# --- end to end ---------------------------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_layout_is_written_checked_and_used(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []

    async def fake_generate(call: ServiceCall):
        asks.append(call)
        return {"data": {"verdict": "log", "headline": "Fine.", "reason": "r", "entity_ids": [], "dedupe_key": "k"}}

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    hass.states.async_set("person.a", "not_home")
    for entity_id, name in ENTITIES:
        kind = {} if "glass" in entity_id else {"device_class": "door"}
        hass.states.async_set(entity_id, "off", kind | {"friendly_name": name})

    entry = MockConfigEntry(domain=DOMAIN, title="House Watch", data={}, options={"ai_task_entity": "ai_task.test"})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None),
        patch("custom_components.house_watch.watcher.learn_power_history", return_value=None),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Configure > House layout: the text is read back before it is saved.
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        assert "layout" in flow["menu_options"]
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "layout"})
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {CONF_LAYOUT: LAYOUT})
        assert flow["step_id"] == "layout_check"
        read_back = flow["description_placeholders"]
        assert read_back["places"] == "9" and read_back["doors"] == "6" and read_back["matched"] == "8"
        assert read_back["missing"] == "Bedroom Window" and read_back["shared"] == "Deck Door"
        assert read_back["unread"] == "Hall: w: Pantry (door)" and read_back["alone"] == "none"
        assert read_back["listening"] == "Yard (1)"
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {})
        await hass.async_block_till_done()
        assert entry.options[CONF_LAYOUT] == LAYOUT.strip() and entry.options["ai_task_entity"] == "ai_task.test"

        # Saving the settings form afterwards keeps the layout.
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "settings"})
        await hass.config_entries.options.async_configure(flow["flow_id"], {"ai_task_entity": "ai_task.test"})
        await hass.async_block_till_done()
        assert entry.options[CONF_LAYOUT] == LAYOUT.strip()

    w = entry.runtime_data
    door = {"device_class": "door"}
    hass.states.async_set("binary_sensor.back_door", "on", door | {"friendly_name": "Back Door"})
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.study_door", "on", door | {"friendly_name": "Study Door"})
    await hass.async_block_till_done()
    w.batcher.flush()
    await w._run_job(await w.jobs.queue.get())
    await hass.async_block_till_done()
    brief = asks[0].data["instructions"]
    assert "Back Door leads outside: Kitchen to Yard. Cameras that see Yard: Yard and Back Lawn." in brief
    assert "Study Door is an inside door, between Hall and Study." in brief
    assert "A walk from Back Door (opened 0 s earlier) to here fits: through Kitchen and Hall, staying inside" in brief
    assert "## Inside" not in brief  # the layout text itself is never sent: only what code worked out from it

    # A camera hears glass break: the judge is told which glass that camera could have heard.
    hass.states.async_set("binary_sensor.yard_glass_break", "on", {"friendly_name": "Yard Glass break"})
    await hass.async_block_till_done()
    w.batcher.flush()
    await w._run_job(await w.jobs.queue.get())
    await hass.async_block_till_done()
    brief = asks[-1].data["instructions"]
    assert "It was heard by the Yard camera, which sees Yard." in brief
    assert "Door and window glass there: Kitchen Window." in brief
    assert "None of those with a sensor opened in the last 5 min" in brief

    ctx = llm.LLMContext(platform="test", context=Context(), language="en", assistant=None, device_id=None)
    api = await llm.async_get_api(hass, DOMAIN, ctx)
    tool = next(t for t in api.tools if t.name == "house_watch_route")
    got = await tool.async_call(hass, llm.ToolInput(tool.name, {"start": "Kitchen", "end": "Landing"}), ctx)
    assert got["ways"] == [
        {
            "through": ["Kitchen", "Hall", "Landing"],
            "sensored_doors_on_the_way": [],
            "stays_inside": True,
            "uses_stairs": True,
        }
    ]
