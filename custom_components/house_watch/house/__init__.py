"""The house as House Watch sees it: settings, entities, people, profile and weather.

Read-only. Nodes ask; nothing here changes Home Assistant.
"""

from .settings import Settings
from .view import House

__all__ = ["House", "Settings"]
