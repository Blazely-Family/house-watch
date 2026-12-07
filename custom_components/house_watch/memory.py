"""Everything House Watch remembers, in one place, with one load and one save.

Saved across restarts:

* baseline:     the picture of normal (learn/baseline.py).
* records:      every finding, newest last (capped at MAX_RECORDS).
* suppressed:   snoozes and "never" answers: dedupe key -> until (0 = forever).
* plates, plate_seen: how often each number plate has been seen, and when.
* bank:         the nightly phrase bank (personality/).
* fired:        when each always-tell-me rule fired this week.
* guidance, changes: standing guidance from the household, and the undo log.
* since:        when each entity really entered its current state.
* pairs:        which changes usually follow which (learn/pairs.py).
* power_learned: the picked meters already learned from history (learn/bootstrap_power.py).
* notebook:     what the model has learned on patrol, filed by subject (patrol/notebook.py).
* patrols:      the patrol log: what the model read and said on each look, newest last.

Kept only while running (rebuilt after a restart):

* timeline:     the last two hours of observations.
* last_motion:  area -> when motion was last seen there.
* last_event_ts: when the house last reported anything (for the health check).
* loads, supplies, volts, plugs: what each meter picked in Configure is doing (power/).
* feed:         the last half hour as the patrol will read it, with its facts (patrol/feed.py).

Nodes are handed the parts they need. Only this file knows the storage format.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, MAX_PATROLS, MAX_RECORDS, STORAGE_VERSION
from .learn.baseline import Baseline
from .learn.pairs import Pairs
from .models import Finding, Observation
from .patrol.feed import Seen
from .patrol.notebook import Notebook
from .personality.phrase_bank import PhraseBank
from .power.load_state import Load
from .power.plug_state import Plug
from .power.supply_state import Supply
from .power.voltage_state import Voltage

# Bump when the way `since` is learned from history changes, so it is learned again.
SINCE_VERSION = 2
MAX_CHANGES = 30
SAVE_DELAY_SECONDS = 120


class Memory:
    """House Watch's state, saved to .storage/house_watch.<entry id>."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Start empty; call async_load to restore."""
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")
        # Saved
        self.baseline = Baseline()
        self.records: deque[Finding] = deque(maxlen=MAX_RECORDS)
        self.suppressed: dict[str, float] = {}
        self.plates: dict[str, int] = {}
        self.plate_seen: dict[str, list[float]] = {}
        self.bank = PhraseBank()
        self.fired: dict[str, list[float]] = {}
        self.guidance: list[dict[str, Any]] = []
        self.changes: list[dict[str, Any]] = []
        self.since: dict[str, list[Any]] = {}  # entity_id -> [state, ts]
        self.since_seeded = False
        self.pairs = Pairs()
        self.power_learned: list[str] = []
        self.notebook = Notebook()
        self.patrols: deque[dict[str, Any]] = deque(maxlen=MAX_PATROLS)
        # Not saved
        self.timeline: deque[Observation] = deque()
        self.last_motion: dict[str, float] = {}
        self.last_event_ts: float | None = None
        self.loads: dict[str, Load] = {}
        self.supplies: dict[str, Supply] = {}
        self.volts: dict[str, Voltage] = {}
        self.plugs: dict[str, Plug] = {}
        self.feed: deque[Seen] = deque()

    async def async_load(self) -> bool:
        """Restore from storage. Returns True when `since` was learned by the current method."""
        data = await self._store.async_load() or {}
        self.baseline = Baseline.from_dict(data.get("baseline"))
        for rec in data.get("records", []):
            self.records.append(Finding.from_dict(rec))
        self.suppressed = dict(data.get("suppressed", {}))
        self.plates = dict(data.get("plates", {}))
        self.plate_seen = {k: list(v) for k, v in data.get("plate_seen", {}).items()}
        self.bank = PhraseBank.from_dict(data.get("bank"))
        self.fired = {k: list(v) for k, v in data.get("fired", {}).items()}
        self.guidance = list(data.get("guidance", []))
        self.changes = list(data.get("changes", []))
        self.since = {k: list(v) for k, v in data.get("since", {}).items()}
        self.since_seeded = data.get("since_version") == SINCE_VERSION
        self.pairs = Pairs.from_dict(data.get("pairs"))
        self.power_learned = list(data.get("power_learned", []))
        self.notebook = Notebook.from_dict(data.get("notebook"))
        self.patrols.extend(data.get("patrols", []))
        return self.since_seeded

    def to_dict(self) -> dict[str, Any]:
        """Everything that is saved, as plain data."""
        return {
            "baseline": self.baseline.to_dict(),
            "records": [r.as_dict() for r in self.records],
            "suppressed": self.suppressed,
            "plates": self.plates,
            "plate_seen": self.plate_seen,
            "bank": self.bank.to_dict(),
            "fired": self.fired,
            "guidance": self.guidance,
            "changes": self.changes[-MAX_CHANGES:],
            "since": self.since,
            "since_version": SINCE_VERSION if self.since_seeded else 0,
            "pairs": self.pairs.to_dict(),
            "power_learned": self.power_learned,
            "notebook": self.notebook.to_dict(),
            "patrols": list(self.patrols),
        }

    def save_later(self) -> None:
        """Save within a couple of minutes (many changes become one write)."""
        self._store.async_delay_save(self.to_dict, SAVE_DELAY_SECONDS)

    async def async_save(self) -> None:
        """Save now (House Watch is stopping)."""
        await self._store.async_save(self.to_dict())
