"""House helper: an entity picked in the settings was given a new entity id.

In:  some saved settings (the options, or one always-tell-me rule), the old
     entity id and the new one.
Out: the settings with the new id wherever the old one was picked (or named
     in square brackets in the layout), or None when the old id wasn't in
     them.

Home Assistant doesn't follow a rename into an integration's settings, so a
renamed meter or rule entity would quietly stop being watched for its job.
No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def renamed_in(
    settings: Mapping[str, Any], old: str, new: str, in_brackets: tuple[str, ...] = ()
) -> dict[str, Any] | None:
    """The settings with `old` replaced by `new` in every picker, or None if nothing changed.

    `in_brackets` names the text settings that mention entities as [entity id]
    (the layout): there, only the bracketed id is replaced.
    """
    out, changed = dict(settings), False
    for key, value in settings.items():
        if value == old:
            out[key], changed = new, True
        elif isinstance(value, list) and old in value:
            out[key], changed = [new if item == old else item for item in value], True
        elif key in in_brackets and isinstance(value, str) and f"[{old}]" in value:
            out[key], changed = value.replace(f"[{old}]", f"[{new}]"), True
    return out if changed else None
