"""Read the Known plates option. No Home Assistant imports.

In:  the option text, one vehicle per line: ``ABC123, ABC1Z3 = Name``.
Out: a dict of normalised plate -> whose vehicle it is ('' when unnamed).

Every plate before the ``=`` (commas between them) belongs to that name, so
a camera's usual misreads can sit next to the real plate. Matching is exact
after normalising, so a stranger one character off is never mistaken for a
known car.
"""

from __future__ import annotations

from typing import Any


def norm_plate(plate: Any) -> str:
    """Upper-case a plate and drop spaces and punctuation."""
    return "".join(ch for ch in str(plate).upper() if ch.isalnum())


def parse_known_plates(text: str) -> dict[str, str]:
    """Map every listed plate (and misread) to its name. A line without ``=`` lists plates with no name."""
    known: dict[str, str] = {}
    for line in text.splitlines():
        plates, _, name = line.partition("=")
        for plate in plates.split(","):
            norm = norm_plate(plate)
            if norm:
                known[norm] = name.strip()
    return known
