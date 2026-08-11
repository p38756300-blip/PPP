"""Local-first runtime, checkpoints, and skills for the CoreCoder AgentLab."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar

from .adapters import AdapterRegistry
from .agent import Agent
from .config import Config
from .llm import LLM, LiteLLM, LLMResponse, ScriptedLLM, ToolCall
from .tools import create_default_tools

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_MAX_CAPTURE_CHARS = 16_000
_SNAPSHOT_SKIP = {".git", ".agentlab", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
_APPROVAL_TOOLS = {"bash", "write_file", "edit_file", "agent"}
_API_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]+")
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~-]+")
_NAMED_SECRET_RE = re.compile(r"(?i)((?:api[_ -]?key|token|password)\s*[:=]\s*)[^\s,;]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        value = _redact(value)
        return value[:_MAX_CAPTURE_CHARS] + "\n... (captured output truncated)" if len(value) > _MAX_CAPTURE_CHARS else value
    if isinstance(value, dict):
        return {str(key): _clip(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clip(item) for item in value]
    return value


def _redact(text: str) -> str:
    """Never persist credential-shaped text in local traces or browser events."""
    text = _API_KEY_RE.sub("sk-[redacted]", text)
    text = _BEARER_RE.sub(r"\1[redacted]", text)
    return _NAMED_SECRET_RE.sub(r"\1[redacted]", text)


@dataclass
class TraceEvent:
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_now)
    sequence: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "data": _clip(self.data), "timestamp": self.timestamp, "sequence": self.sequence}


@dataclass
class RunTrace:
    task: str
    model: str
    source: str = "live"
    workspace: str = ""
    skill: str | None = None
    adapter: str = "corecoder"
    run_id: str = field(default_factory=lambda: f"run_{uuid.uuid4().hex[:12]}")
    status: str = "running"
    started_at: str = field(default_factory=_now)
    ended_at: str | None = None
    result: str = ""
    error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    events: list[TraceEvent] = field(default_factory=list)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)
    _listeners: list[Callable[[RunTrace, TraceEvent], None]] = field(default_factory=list, repr=False, compare=False)

    def add(self, event_type: str, data: dict[str, Any] | None = None) -> TraceEvent:
        with self._lock:
            event = TraceEvent(event_type, _clip(data or {}), sequence=len(self.events) + 1)
            self.events.append(event)
            listeners = list(self._listeners)
        for listener in listeners:
            listener(self, event)
        return event

    def listen(self, callback: Callable[[RunTrace, TraceEvent], None]):
        with self._lock:
            self._listeners.append(callback)

    def finish(self, result: str, status: str = "completed", error: str | None = None,
               usage: dict[str, Any] | None = None):
        with self._lock:
            self.result = _clip(result)
            self.status = status
            self.error = _clip(error) if error else None
            self.usage = _clip(usage or self.usage)
            self.ended_at = _now()

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "run_id": self.run_id, "task": self.task, "model": self.model, "source": self.source,
                "workspace": self.workspace, "skill": self.skill, "status": self.status,
                "adapter": self.adapter,
                "started_at": self.started_at, "ended_at": self.ended_at, "result": self.result,
                "error": self.error, "events": [event.to_dict() for event in self.events],
                "usage": self.usage,
            }


class TraceStore:
    """Portable JSON trace store. Files are written atomically under one root."""

    def __init__(self, root: str | Path | None = None):
        configured = os.getenv("AGENTLAB_HOME")
        self.root = Path(root or configured or (Path.cwd() / ".agentlab" / "runs")).expanduser().resolve()
        self._lock = threading.RLock()

    def save(self, trace: RunTrace) -> Path:
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._path(trace.run_id)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(trace.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
            return path

    def load(self, run_id: str) -> dict[str, Any] | None:
        path = self._path(run_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def list_runs(self) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        runs = []
        for path in self.root.glob("run_*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                runs.append({
                    "run_id": data.get("run_id", path.stem), "task": data.get("task", ""),
                    "model": data.get("model", "?"), "source": data.get("source", "live"),
                    "skill": data.get("skill"), "status": data.get("status", "unknown"),
                    "adapter": data.get("adapter", "corecoder"),
                    "started_at": data.get("started_at", ""), "ended_at": data.get("ended_at"),
                    "event_count": len(data.get("events", [])),
                })
            except (OSError, json.JSONDecodeError):
                continue
        return sorted(runs, key=lambda run: run["started_at"], reverse=True)

    def _path(self, run_id: str) -> Path:
        if not _SAFE_ID.fullmatch(run_id):
            raise ValueError("Invalid run id")
        path = (self.root / f"{run_id}.json").resolve()
        if path.parent != self.root:
            raise ValueError("Invalid run id")
        return path


class CheckpointStore:
    """Context plus workspace snapshots for replayable branch starting points."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def capture(self, run_id: str, messages: list[dict], workspace: str | Path) -> dict[str, Any]:
        run_root = self.root / self._safe_id(run_id)
        run_root.mkdir(parents=True, exist_ok=True)
        checkpoint_id = f"cp_{len(list(run_root.glob('cp_*'))) + 1:03d}"
        checkpoint = run_root / checkpoint_id
        checkpoint.mkdir()
        (checkpoint / "messages.json").write_text(json.dumps(copy.deepcopy(messages), ensure_ascii=False, indent=2), encoding="utf-8")
        source = Path(workspace).resolve()
        copied = False
        skipped_reason = ""
        if source.is_dir():
            limit = max(1, int(os.getenv("AGENTLAB_MAX_SNAPSHOT_MB", "64"))) * 1024 * 1024
            size = self._estimate_size(source, limit)
            if size > limit:
                skipped_reason = f"workspace exceeds AGENTLAB_MAX_SNAPSHOT_MB ({limit // 1024 // 1024} MB)"
            else:
                shutil.copytree(source, checkpoint / "workspace", ignore=self._ignore, dirs_exist_ok=True)
                copied = True
        meta = {
            "checkpoint_id": checkpoint_id, "run_id": run_id, "workspace_copied": copied,
            "snapshot_bytes": size if source.is_dir() else 0, "skipped_reason": skipped_reason,
            "created_at": _now(),
        }
        (checkpoint / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return meta

    def restore_branch(self, run_id: str, checkpoint_id: str) -> tuple[list[dict], Path]:
        checkpoint = self.root / self._safe_id(run_id) / self._safe_id(checkpoint_id)
        messages = json.loads((checkpoint / "messages.json").read_text(encoding="utf-8"))
        source = checkpoint / "workspace"
        if not source.is_dir():
            raise ValueError("Checkpoint has no workspace snapshot")
        target = self.root.parent / "branches" / f"branch_{uuid.uuid4().hex[:10]}"
        shutil.copytree(source, target)
        return messages, target

    @staticmethod
    def _ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in _SNAPSHOT_SKIP}

    def _estimate_size(self, root: Path, limit: int) -> int:
        total = 0
        for path in root.rglob("*"):
            if any(part in _SNAPSHOT_SKIP for part in path.relative_to(root).parts):
                continue
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
                if total > limit:
                    return total
        return total

    @staticmethod
    def _safe_id(value: str) -> str:
        if not _SAFE_ID.fullmatch(value):
            raise ValueError("Invalid checkpoint id")
        return value


@dataclass
class Skill:
    name: str
    description: str
    triggers: list[str]
    instructions: str
    allowed_tools: list[str]
    verification: str = ""
    status: str = "draft"
    version: str = "0.1"
    origin: str = "manual"
    evidence_run_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "description": self.description, "triggers": self.triggers,
            "instructions": self.instructions, "allowed_tools": self.allowed_tools,
            "verification": self.verification, "status": self.status, "version": self.version,
            "origin": self.origin, "evidence_run_ids": self.evidence_run_ids,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Skill:
        return cls(
            name=str(data["name"]), description=str(data.get("description", "")),
            triggers=[str(value).lower() for value in data.get("triggers", [])],
            instructions=str(data.get("instructions", "")),
            allowed_tools=[str(value) for value in data.get("allowed_tools", [])],
            verification=str(data.get("verification", "")), status=str(data.get("status", "draft")),
            version=str(data.get("version", "0.1")),
            origin=str(data.get("origin", "manual")),
            evidence_run_ids=[str(value) for value in data.get("evidence_run_ids", [])],
        )


class SkillRegistry:
    """Versioned, local Skill manifests with explicit activation."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def list(self) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        skills = []
        for path in self.root.glob("*.json"):
            try:
                skills.append(Skill.from_dict(json.loads(path.read_text(encoding="utf-8"))).to_dict())
            except (OSError, ValueError, json.JSONDecodeError, KeyError):
                continue
        return sorted(skills, key=lambda skill: skill["name"])

    def get(self, name: str) -> Skill | None:
        path = self._path(name)
        if not path.exists():
            return None
        return Skill.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, skill: Skill) -> Skill:
        if not skill.name or not skill.allowed_tools or not skill.instructions:
            raise ValueError("A skill needs a name, instructions, and at least one allowed tool")
        known_tools = {tool.name for tool in create_default_tools()}
        unknown = sorted(set(skill.allowed_tools) - known_tools)
        if unknown:
            raise ValueError(f"Skill references unknown tools: {', '.join(unknown)}")
        self.root.mkdir(parents=True, exist_ok=True)
        self._path(skill.name).write_text(json.dumps(skill.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return skill

    def activate(self, name: str) -> Skill:
        skill = self.get(name)
        if skill is None:
            raise ValueError("Skill not found")
        skill.status = "active"
        return self.save(skill)

    def resolve(self, task: str, requested: str | None = None) -> Skill | None:
        if requested:
            skill = self.get(requested)
            if skill is None or skill.status != "active":
                raise ValueError("Requested skill is not active")
            return skill
        text = task.lower()
        for raw in self.list():
            skill = Skill.from_dict(raw)
            if skill.status == "active" and any(trigger in text for trigger in skill.triggers):
                return skill
        return None

    def _path(self, name: str) -> Path:
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-_")
        if not slug:
            raise ValueError("Invalid skill name")
        path = (self.root / f"{slug}.json").resolve()
        if path.parent != self.root:
            raise ValueError("Invalid skill name")
        return path


class SkillLearner:
    """Derive reviewable Skill drafts from repeated successful trajectories."""

    _STOP_WORDS: ClassVar[set[str]] = {
        "the", "and", "with", "from", "this", "that", "then", "only", "current",
        "directory", "task", "file", "code", "run",
    }

    def __init__(self, store: TraceStore, registry: SkillRegistry):
        self.store = store
        self.registry = registry

    def learn(self, min_runs: int | None = None) -> list[Skill]:
        required = min_runs or max(2, int(os.getenv("AGENTLAB_SKILL_MIN_RUNS", "3")))
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        for summary in self.store.list_runs():
            if summary["status"] != "completed":
                continue
            run = self.store.load(summary["run_id"])
            if not run or any(event["type"] in {"error.tool", "error.raised"} for event in run.get("events", [])):
                continue
            sequence = tuple(event["data"].get("name", "") for event in run["events"] if event["type"] == "tool.completed")
            if sequence:
                groups.setdefault(sequence, []).append(run)

        proposals = []
        for sequence, runs in groups.items():
            if len(runs) < required:
                continue
            name = "learned-" + "-".join(sequence[:3])
            evidence = sorted(run["run_id"] for run in runs)
            existing = self.registry.get(name)
            if existing and existing.status == "active":
                continue
            triggers = self._common_tokens([run.get("task", "") for run in runs])
            verification = "Run the relevant verification command and inspect its output."
            if any(event["type"] == "test.evidence" for run in runs for event in run.get("events", [])):
                verification = "Run the relevant test command and require a passing result."
            skill = Skill(
                name=name,
                description=f"Learned from {len(runs)} successful runs with the same tool sequence.",
                triggers=triggers,
                instructions=("Follow this observed tool sequence: " + " -> ".join(sequence) + ". "
                              "Read context before editing, use only the listed tools, and stop when verification fails."),
                allowed_tools=list(dict.fromkeys(sequence)),
                verification=verification,
                status="draft",
                origin="trajectory-learner",
                evidence_run_ids=evidence,
            )
            self.registry.save(skill)
            proposals.append(skill)
        return proposals

    def _common_tokens(self, tasks: list[str]) -> list[str]:
        counts: dict[str, int] = {}
        for task in tasks:
            for token in set(re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", task.lower())) - self._STOP_WORDS:
                counts[token] = counts.get(token, 0) + 1
        threshold = max(1, len(tasks) // 2)
        return [token for token, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])) if count >= threshold][:4]


class AgentLabRunner:
    """Run or resume CoreCoder agents while collecting observable evidence."""

    def __init__(self, store: TraceStore | None = None):
        self.store = store or TraceStore()
        base = self.store.root.parent
        self.checkpoints = CheckpointStore(base / "checkpoints")
        self.skills = SkillRegistry(base / "skills")
        self.adapters = AdapterRegistry()
        self.skill_learner = SkillLearner(self.store, self.skills)

    def create_trace(self, task: str, model: str, source: str, workspace: Path, skill: Skill | None = None,
                     adapter: str = "corecoder") -> RunTrace:
        self.adapters.get(adapter)
        trace = RunTrace(task=task, model=model, source=source, workspace=str(workspace), skill=skill.name if skill else None, adapter=adapter)
        trace.add("run.started", {"task": task, "model": model, "source": source, "skill": trace.skill, "adapter": adapter})
        return trace

    def run_demo(self) -> RunTrace:
        """Synchronous offline helper retained for tests and library callers."""
        workspace = Path(tempfile.mkdtemp(prefix="agentlab-demo-"))
        agent = self.build_demo_agent(workspace)
        trace = self.create_trace("Create and verify a Fibonacci implementation.", agent.llm.model, "demo", workspace)
        return self.run(agent, trace.task, trace)

    def run(self, agent: Agent, task: str, trace: RunTrace | None = None, resume: bool = False,
            capture_checkpoints: bool = False) -> RunTrace:
        trace = trace or self.create_trace(task, getattr(agent.llm, "model", "unknown"), "live", agent.workspace)
        def record(event_type: str, data: dict):
            trace.add(event_type, data)
            if event_type == "tool.completed":
                self._record_artifacts(trace, data)

        def checkpoint(data: dict):
            meta = self.checkpoints.capture(trace.run_id, data["messages"], agent.workspace)
            trace.add("checkpoint.created", {**meta, "round": data["round"]})

        try:
            checkpoint_callback = checkpoint if capture_checkpoints else None
            if resume:
                result = agent.resume(on_event=record, on_approval=trace_approval(trace), on_checkpoint=checkpoint_callback)
            else:
                result = agent.chat(task, on_event=record, on_approval=trace_approval(trace), on_checkpoint=checkpoint_callback)
            trace.finish(result, usage=self._usage(agent))
            trace.add("run.finished", {"status": "completed", "result": result})
        except Exception as exc:  # noqa: BLE001 - persist any runtime failure as evidence
            message = f"{type(exc).__name__}: {exc}"
            trace.add("error.raised", {"message": message})
            trace.finish("", status="failed", error=message, usage=self._usage(agent))
            trace.add("run.finished", {"status": "failed", "error": message})
        finally:
            self.store.save(trace)
        return trace

    def build_live_agent(self, task: str, workspace: Path, model: str | None = None, skill_name: str | None = None) -> tuple[Agent, Skill | None]:
        config = Config.from_env()
        if not config.api_key:
            raise ValueError("No API key configured. Set OPENAI_API_KEY before starting a live run.")
        skill = self.skills.resolve(task, skill_name)
        tools = create_default_tools()
        if skill:
            allowed = set(skill.allowed_tools)
            tools = [tool for tool in tools if tool.name in allowed]
        llm_class = LiteLLM if config.provider == "litellm" else LLM
        llm = llm_class(
            model=model or config.model, api_key=config.api_key, base_url=config.base_url,
            temperature=config.temperature, max_tokens=config.max_tokens,
        )
        return Agent(llm=llm, tools=tools, max_context_tokens=config.max_context_tokens,
                     instructions=(skill.instructions + "\nVerification: " + skill.verification) if skill else "",
                     workspace=workspace), skill

    def build_demo_agent(self, workspace: Path, branch: bool = False) -> Agent:
        if branch:
            return Agent(llm=ScriptedLLM([LLMResponse("Branch replay completed from the selected checkpoint.")]), workspace=workspace)
        fib_path = workspace / "fib.py"
        test_path = workspace / "test_fib.py"
        fib_code = "def fib(n):\n    return n\n"
        fixed_code = "def fib(n):\n    if n < 2:\n        return n\n    a, b = 0, 1\n    for _ in range(2, n + 1):\n        a, b = b, a + b\n    return b\n"
        test_code = "from fib import fib\n\ndef test_fib():\n    assert fib(10) == 55\n"
        verify = f'cd "{workspace}" && "{sys.executable}" -c "from fib import fib; assert fib(10) == 55; print(\'1 passed\')"'
        script = [
            LLMResponse("I will create a small failing implementation and its test.", [
                ToolCall("demo-1", "write_file", {"file_path": str(fib_path), "content": fib_code}),
                ToolCall("demo-2", "write_file", {"file_path": str(test_path), "content": test_code}),
            ]),
            LLMResponse("The implementation is incomplete; I will make the smallest correct edit.", [
                ToolCall("demo-3", "edit_file", {"file_path": str(fib_path), "old_string": fib_code, "new_string": fixed_code}),
            ]),
            LLMResponse("I will verify the result with an isolated assertion.", [
                ToolCall("demo-4", "bash", {"command": verify}),
            ]),
            LLMResponse("The verification passed. The Fibonacci implementation now handles fib(10) correctly."),
        ]
        return Agent(llm=ScriptedLLM(script), workspace=workspace)

    @staticmethod
    def _record_artifacts(trace: RunTrace, data: dict):
        result, name, arguments = str(data.get("result", "")), data.get("name"), data.get("arguments", {})
        if name == "edit_file" and "\n--- " in result:
            trace.add("artifact.diff", {"tool_call_id": data.get("tool_call_id"), "file_path": arguments.get("file_path"), "diff": result.split("\n", 1)[-1]})
        if name == "bash" and any(marker in str(arguments.get("command", "")).lower() for marker in ("pytest", "unittest", "assert ", "test_")):
            trace.add("test.evidence", {"tool_call_id": data.get("tool_call_id"), "command": arguments.get("command"), "output": result, "passed": "[exit code:" not in result and "error" not in result.lower()})
        if result.startswith(("Error", "⚠ Blocked", "Blocked by")):
            trace.add("error.tool", {"tool_call_id": data.get("tool_call_id"), "name": name, "message": result})

    @staticmethod
    def _usage(agent: Agent) -> dict[str, Any]:
        llm = agent.llm
        return {
            "prompt_tokens": getattr(llm, "total_prompt_tokens", 0),
            "completion_tokens": getattr(llm, "total_completion_tokens", 0),
            "estimated_cost_usd": getattr(llm, "estimated_cost", None),
        }


def trace_approval(_trace: RunTrace):
    """Default non-interactive approval hook; RunManager replaces it for live runs."""
    return lambda _name, _arguments: True


class ManagedRun:
    def __init__(self, runner: AgentLabRunner, trace: RunTrace):
        self.runner = runner
        self.trace = trace
        self.condition = threading.Condition(threading.RLock())
        self.pending: dict[str, dict[str, Any]] = {}
        self.thread: threading.Thread | None = None
        trace.listen(self._persist_and_notify)

    def _persist_and_notify(self, trace: RunTrace, _event: TraceEvent):
        self.runner.store.save(trace)
        with self.condition:
            self.condition.notify_all()

    def approval(self, name: str, arguments: dict) -> bool:
        if name not in _APPROVAL_TOOLS:
            return True
        approval_id = f"approval_{uuid.uuid4().hex[:10]}"
        with self.condition:
            self.pending[approval_id] = {"name": name, "arguments": _clip(arguments), "decision": None}
            self.trace.add("approval.requested", {"approval_id": approval_id, "name": name, "arguments": arguments})
            timeout = max(1, int(os.getenv("AGENTLAB_APPROVAL_TIMEOUT", "300")))
            deadline = time.monotonic() + timeout
            while self.pending[approval_id]["decision"] is None and time.monotonic() < deadline:
                self.condition.wait(max(0.1, deadline - time.monotonic()))
            approved = bool(self.pending[approval_id]["decision"])
            self.pending.pop(approval_id, None)
            self.trace.add("approval.resolved", {"approval_id": approval_id, "approved": approved, "reason": "user" if approved else "rejected_or_timed_out"})
            return approved

    def decide(self, approval_id: str, approved: bool):
        with self.condition:
            pending = self.pending.get(approval_id)
            if pending is None:
                raise ValueError("Approval request not found")
            pending["decision"] = approved
            self.condition.notify_all()

    def event_stream(self, after: int = 0):
        cursor = after
        while True:
            with self.condition:
                events = [event.to_dict() for event in self.trace.events if event.sequence > cursor]
                terminal = self.trace.status in {"completed", "failed"}
                if not events and not terminal:
                    self.condition.wait(timeout=15)
                    events = [event.to_dict() for event in self.trace.events if event.sequence > cursor]
                for event in events:
                    cursor = event["sequence"]
                    yield event
                if terminal:
                    return


class RunManager:
    """Background execution, SSE subscribers, approval gates, forks, and comparisons."""

    def __init__(self, runner: AgentLabRunner | None = None):
        self.runner = runner or AgentLabRunner()
        self.runs: dict[str, ManagedRun] = {}
        self._lock = threading.RLock()

    def start_demo(self) -> RunTrace:
        workspace = Path(tempfile.mkdtemp(prefix="agentlab-demo-"))
        agent = self.runner.build_demo_agent(workspace)
        trace = self.runner.create_trace("Create and verify a Fibonacci implementation.", agent.llm.model, "demo", workspace)
        return self._start(trace, agent, resume=False)

    def start_live(self, task: str, model: str | None = None, skill_name: str | None = None, workspace: Path | None = None,
                   history: list[dict] | None = None, adapter: str = "corecoder") -> RunTrace:
        self.runner.adapters.get(adapter)
        if adapter != "corecoder":
            raise ValueError(f"Adapter '{adapter}' is registered but has no execution bridge installed")
        workspace = (workspace or Path.cwd()).resolve()
        agent, skill = self.runner.build_live_agent(task, workspace, model, skill_name)
        trace = self.runner.create_trace(task, agent.llm.model, "branch" if history else "live", workspace, skill, adapter)
        if history:
            agent.messages = history
        return self._start(trace, agent, resume=history is not None)

    def fork(self, run_id: str, checkpoint_id: str, model: str | None = None) -> RunTrace:
        parent = self.get(run_id)
        if parent is None:
            raise ValueError("Parent run not found")
        messages, workspace = self.runner.checkpoints.restore_branch(run_id, checkpoint_id)
        if parent.get("source") == "demo":
            agent = self.runner.build_demo_agent(workspace, branch=True)
            agent.messages = messages
            trace = self.runner.create_trace(parent["task"], agent.llm.model, "branch", workspace)
            return self._start(trace, agent, resume=True)
        return self.start_live(parent["task"], model=model, workspace=workspace, history=messages)

    def _start(self, trace: RunTrace, agent: Agent, resume: bool) -> RunTrace:
        managed = ManagedRun(self.runner, trace)
        with self._lock:
            self.runs[trace.run_id] = managed

        def worker():
            # Inline runner execution so the Agent receives the managed approval gate.
            self._run_managed(managed, agent, resume)

        managed.thread = threading.Thread(target=worker, name=trace.run_id, daemon=True)
        managed.thread.start()
        return trace

    def _run_managed(self, managed: ManagedRun, agent: Agent, resume: bool):
        trace = managed.trace

        def record(event_type: str, data: dict):
            trace.add(event_type, data)
            if event_type == "tool.completed":
                self.runner._record_artifacts(trace, data)

        def checkpoint(data: dict):
            meta = self.runner.checkpoints.capture(trace.run_id, data["messages"], agent.workspace)
            trace.add("checkpoint.created", {**meta, "round": data["round"]})

        try:
            result = agent.resume(on_event=record, on_approval=managed.approval, on_checkpoint=checkpoint) if resume else agent.chat(trace.task, on_event=record, on_approval=managed.approval, on_checkpoint=checkpoint)
            trace.finish(result, usage=self.runner._usage(agent))
            trace.add("run.finished", {"status": "completed", "result": result})
        except Exception as exc:  # noqa: BLE001 - report failures to the live trace
            message = f"{type(exc).__name__}: {exc}"
            trace.add("error.raised", {"message": message})
            trace.finish("", status="failed", error=message, usage=self.runner._usage(agent))
            trace.add("run.finished", {"status": "failed", "error": message})

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            managed = self.runs.get(run_id)
        return managed.trace.to_dict() if managed else self.runner.store.load(run_id)

    def list(self) -> list[dict[str, Any]]:
        saved = {run["run_id"]: run for run in self.runner.store.list_runs()}
        with self._lock:
            for run_id, managed in self.runs.items():
                data = managed.trace.to_dict()
                saved[run_id] = {key: data.get(key) for key in ("run_id", "task", "model", "source", "skill", "status", "started_at", "ended_at")}
                saved[run_id]["event_count"] = len(data["events"])
        return sorted(saved.values(), key=lambda run: run["started_at"], reverse=True)

    def stream(self, run_id: str, after: int = 0):
        with self._lock:
            managed = self.runs.get(run_id)
        if managed:
            yield from managed.event_stream(after)
            return
        run = self.runner.store.load(run_id)
        if run is None:
            raise ValueError("Run not found")
        for event in run.get("events", []):
            if event.get("sequence", 0) > after:
                yield event

    def decide(self, run_id: str, approval_id: str, approved: bool):
        with self._lock:
            managed = self.runs.get(run_id)
        if not managed:
            raise ValueError("Run is no longer active")
        managed.decide(approval_id, approved)

    def compare(self, left_id: str, right_id: str) -> dict[str, Any]:
        left, right = self.get(left_id), self.get(right_id)
        if left is None or right is None:
            raise ValueError("Both runs must exist")
        def metrics(run):
            events = run.get("events", [])
            return {"status": run.get("status"), "events": len(events), "tools": sum(event["type"] == "tool.completed" for event in events), "tests": sum(event["type"] == "test.evidence" for event in events), "checkpoints": sum(event["type"] == "checkpoint.created" for event in events)}
        return {"left": left, "right": right, "left_metrics": metrics(left), "right_metrics": metrics(right)}

    def learn_skills(self) -> list[dict[str, Any]]:
        return [skill.to_dict() for skill in self.runner.skill_learner.learn()]
