"""Judge node: the one place House Watch talks to the language model.

In:  a task name, instructions, an answer structure, optional image attachments, a timeout.
Out: the model's structured answer, or None if anything went wrong.

Every LLM call (triage, review, camera looks, phrase bank) goes through
here, so availability and latency are tracked in one spot for the health
check and the "LLM available" sensor. It calls Home Assistant's
ai_task.generate_data on the AI Task entity chosen in Configure.

The second opinion (judge/second_opinion.py) comes through here too, on its
own entity and marked optional: it is allowed to run out of time, so its
failures say nothing about whether the main model is working. `converse`
is the same thing for a conversation agent, which can use tools.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from ..const import CONF_AI_TASK_ENTITY
from .time_limit import time_limit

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
        self.warm = False  # True once the main model has answered since its last failure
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
        entity_id: str | None = None,
        optional: bool = False,
    ) -> Any:
        """Ask once. Any failure (timeout, error, unavailable) returns None and marks the LLM unavailable.

        `entity_id` asks a different AI Task than the one in Configure. An
        `optional` call leaves availability and latency alone.
        Until the main model has answered once (after start-up or a failure),
        its calls get at least the warm-up limit, so a model that is still
        loading is not cut off (judge/time_limit.py). Calls to another entity
        keep their own limit.
        """
        started = time.monotonic()
        main = entity_id is None
        payload: dict[str, Any] = {
            "task_name": task_name,
            "entity_id": entity_id or self.house.options[CONF_AI_TASK_ENTITY],
            "instructions": instructions,
            "structure": struct,
        }
        if attachments:
            payload["attachments"] = attachments
        try:
            warm = self.warm or not main
            limit = time_limit(timeout, warm=warm, warm_up=self.house.settings.tunables["warm_up_seconds"])
            async with asyncio.timeout(limit):
                resp = await self.house.hass.services.async_call(
                    "ai_task", "generate_data", payload, blocking=True, return_response=True
                )
        except Exception as err:  # noqa: BLE001 - any failure means fall back
            if main:
                self.warm = False
            if optional:
                _LOGGER.debug("House Watch optional LLM call gave no answer: %r", err)
                return None
            _LOGGER.warning("House Watch LLM call failed: %s", err or type(err).__name__)
            self.available = False
            return None
        if main:
            self.warm = True
        if not optional:
            self.available = True
            self.last_latency = round(time.monotonic() - started, 2)
        return (resp or {}).get("data")

    async def converse(self, agent_id: str, text: str, *, timeout: float) -> str | None:
        """Say one thing to a conversation agent and return what it said back, or None. Always optional.

        The call carries no user, so any House Watch tool the agent uses can
        only read (llm_api.py lets administrators alone change things).
        """
        try:
            async with asyncio.timeout(timeout):
                resp = await self.house.hass.services.async_call(
                    "conversation", "process", {"agent_id": agent_id, "text": text}, blocking=True, return_response=True
                )
        except Exception as err:  # noqa: BLE001 - the first answer stands
            _LOGGER.debug("House Watch conversation call gave no answer: %r", err)
            return None
        try:
            return str(resp["response"]["speech"]["plain"]["speech"])
        except (KeyError, TypeError):
            return None
