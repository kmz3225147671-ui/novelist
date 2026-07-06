"""Runtime facades shared by novelist adapters."""

from novelist_core.runtime.agent import (
    ask_agent,
    delete_thread,
    full_thread_id,
    list_threads,
    stream_agent_events,
    thread_prefix,
)
from novelist_core.runtime.lifecycle import DoctorCheck, doctor, initialize_core, shutdown_core

__all__ = [
    "DoctorCheck",
    "ask_agent",
    "delete_thread",
    "doctor",
    "full_thread_id",
    "initialize_core",
    "list_threads",
    "shutdown_core",
    "stream_agent_events",
    "thread_prefix",
]
