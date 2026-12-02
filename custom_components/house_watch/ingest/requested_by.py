"""Ingest enricher: which person pressed it.

In:  a Change, its Observation, the House.  Out: obs.attrs["by"] when a
     request (button, lock, cover command...) came from a Home Assistant
     user linked to a person.

Lets delivery tell the person who caused something first (deliver/actors.py),
and lets the model know a door was opened on purpose.
"""

from __future__ import annotations

from ..house import House
from ..kinds import is_request
from ..models import Observation
from .change import Change


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Add the person behind a user-made request."""
    user_id = change.new.context.user_id
    if not user_id or not is_request(obs):
        return
    who = house.person_for_user(user_id)
    if who:
        obs.attrs["by"] = who
