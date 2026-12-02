"""Judge node: the one place House Watch talks to the language model.

In:  a task name, instructions, an answer structure, optional image attachments, a timeout.
Out: the model's structured answer, or None if anything went wrong.

Every LLM call (triage, review, camera looks, phrase bank) goes through
here, so availability and latency are tracked in one spot for the health
check and the "LLM available" sensor. It calls Home Assistant's
ai_task.generate_data on the AI Task entity chosen in Configure.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from ..const import CONF_AI_TASK_ENTITY

if TYPE_CHECKING:
    from ..house import House

_LOGGER = logging.getLogger(__name__)

LLM_TIMEOUT = 45


class AskAI:
    """Calls the AI Task entity and remembers whether it's answering."""

    def __init__(self, house: House) -> None:
        """Nothing asked yet."""
        self.house = house
        self.available: bool | None = None  # None until the first call
        self.last_latency: float | None = None

    def ready(self) -> bool:
        """True when the LLM is switched on and an AI Task entity is chosen."""
        return bool(self.house.settings.switches["llm_triage"] and self.house.options.get(CONF_AI_TASK_ENTITY))

    async def __call__(
        self,
        task_name: str,
        instructions: str,
        *,
        struct: dict[str, Any],
        attachments: list[dict[str, str]] | None = None,
        timeout: float = LLM_TIMEOUT,
    ) -> Any:
        """Ask once. Any failure (timeout, error, unavailable) returns None and marks the LLM unavailable."""
        started = time.monotonic()
        payload: dict[str, Any] = {
            "task_name": task_name,
            "entity_id": self.house.options[CONF_AI_TASK_ENTITY],
            "instructions": instructions,
            "structure": struct,
        }
        if attachments:
            payload["attachments"] = attachments
        try:
            async with asyncio.timeout(timeout):
                resp = await self.house.hass.services.async_call(
                    "ai_task", "generate_data", payload, blocking=True, return_response=True
                )
        except Exception as err:  # noqa: BLE001 - any failure means fall back
            _LOGGER.warning("House Watch LLM call failed: %s", err)
            self.available = False
            return None
        self.available = True
        self.last_latency = round(time.monotonic() - started, 2)
        return (resp or {}).get("data")
