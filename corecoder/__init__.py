"""CoreCoder - Minimal AI coding agent inspired by Claude Code's architecture."""

__version__ = "0.5.0"

from corecoder.agent import Agent
from corecoder.agentlab import AgentLabRunner, TraceStore
from corecoder.config import Config
from corecoder.llm import LLM
from corecoder.tools import ALL_TOOLS

__all__ = ["ALL_TOOLS", "LLM", "Agent", "AgentLabRunner", "Config", "TraceStore", "__version__"]
