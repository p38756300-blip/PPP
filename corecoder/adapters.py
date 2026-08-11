"""Framework-neutral AgentLab adapter contract.

Adapters translate a framework's observable events into AgentLab's stable event
vocabulary. They deliberately do not request hidden reasoning from a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

STANDARD_EVENTS = {
    "run.started", "run.resumed", "input.received", "model.requested", "model.responded",
    "tool.requested", "tool.started", "tool.completed", "approval.requested",
    "approval.resolved", "checkpoint.created", "artifact.diff", "test.evidence",
    "error.tool", "error.raised", "run.completed", "run.finished",
}


@dataclass(frozen=True)
class AdapterInfo:
    name: str
    display_name: str
    capabilities: tuple[str, ...]
    installed: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "capabilities": list(self.capabilities),
            "installed": self.installed,
        }


class AgentAdapter:
    """Base class for a framework adapter.

    Implement ``normalize_event`` when mapping LangGraph, Hermes, OpenAI Agents
    SDK, or another runtime. The execution layer remains framework-specific;
    AgentLab consumes only these normalized public events.
    """

    info: AdapterInfo

    def normalize_event(self, event_type: str, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if event_type not in STANDARD_EVENTS:
            raise ValueError(f"Unsupported AgentLab event: {event_type}")
        return event_type, data


class CoreCoderAdapter(AgentAdapter):
    """Adapter for CoreCoder's native callbacks in ``Agent.chat``."""

    info = AdapterInfo(
        name="corecoder",
        display_name="CoreCoder",
        capabilities=("live-events", "approval", "checkpoint", "branch", "skills", "cost"),
    )


class AdapterRegistry:
    def __init__(self):
        self._adapters: dict[str, AgentAdapter] = {}
        self.register(CoreCoderAdapter())

    def register(self, adapter: AgentAdapter):
        self._adapters[adapter.info.name] = adapter

    def get(self, name: str) -> AgentAdapter:
        try:
            return self._adapters[name]
        except KeyError as exc:
            raise ValueError(f"Adapter '{name}' is not installed") from exc

    def list(self) -> list[dict[str, Any]]:
        return [adapter.info.to_dict() for adapter in self._adapters.values()]
