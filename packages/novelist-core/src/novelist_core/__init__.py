"""Reusable core for the local open-source novelist agent engine."""

from novelist_core.agents.factory import create_user_agent
from novelist_core.settings import Settings, get_settings

__version__ = "0.1.0"

__all__ = [
    "Settings",
    "create_user_agent",
    "get_settings",
]
