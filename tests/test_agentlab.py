import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from urllib.request import urlopen

from corecoder.agent import Agent
from corecoder.agentlab import AgentLabRunner, RunManager, RunTrace, Skill, TraceStore, _clip
from corecoder.agentlab_web import _Handler
from corecoder.llm import LLMResponse, ScriptedLLM, ToolCall
from corecoder.tools.base import Tool
from corecoder.tools.write import WriteFileTool


class _TestCommandTool(Tool):
    name = "bash"
    description = "Deterministic test command for AgentLab tests."
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
    }

    def execute(self, command: str) -> str:
        assert "pytest" in command
        return "1 passed"


def test_agentlab_records_corecoder_events_and_evidence(tmp_path):
    store = TraceStore(tmp_path)
    runner = AgentLabRunner(store)
    agent = Agent(
        llm=ScriptedLLM([
            LLMResponse(tool_calls=[ToolCall(id="test-1", name="bash", arguments={"command": "pytest -q"})]),
            LLMResponse(content="The test passed."),
        ]),
        tools=[_TestCommandTool()],
    )

    trace = runner.run(agent, "Run the target test.")

    event_types = [event.type for event in trace.events]
    assert trace.status == "completed"
    assert trace.result == "The test passed."
    assert event_types == [
        "run.started",
        "input.received",
        "model.requested",
        "model.responded",
        "tool.requested",
        "tool.started",
        "tool.completed",
        "test.evidence",
        "model.requested",
        "model.responded",
        "run.completed",
        "run.finished",
    ]
    evidence = next(event for event in trace.events if event.type == "test.evidence")
    assert evidence.data["passed"] is True
    assert store.load(trace.run_id)["result"] == "The test passed."
    assert store.list_runs()[0]["run_id"] == trace.run_id


def test_trace_store_rejects_path_traversal(tmp_path):
    store = TraceStore(tmp_path)

    try:
        store.load("../../outside")
    except ValueError:
        pass
    else:
        raise AssertionError("TraceStore accepted a traversal run ID")


def test_agentlab_demo_creates_a_complete_trace(tmp_path):
    trace = AgentLabRunner(TraceStore(tmp_path)).run_demo()

    event_types = [event.type for event in trace.events]
    assert trace.status == "completed"
    assert "artifact.diff" in event_types
    assert "test.evidence" in event_types
    assert "run.completed" in event_types


def test_agentlab_web_serves_local_ui_and_run_api(tmp_path):
    handler = type("TestHandler", (_Handler,), {"manager": RunManager(AgentLabRunner(TraceStore(tmp_path)))})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address

    try:
        with urlopen(f"http://{host}:{port}/") as response:
            assert response.status == 200
            assert b"AgentLab" in response.read()
        with urlopen(f"http://{host}:{port}/api/runs") as response:
            assert json.loads(response.read()) == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_managed_run_pauses_for_approval_and_creates_checkpoint(tmp_path):
    runner = AgentLabRunner(TraceStore(tmp_path / "runs"))
    manager = RunManager(runner)
    target = tmp_path / "workspace" / "result.txt"
    target.parent.mkdir()
    agent = Agent(
        llm=ScriptedLLM([
            LLMResponse(tool_calls=[ToolCall(id="write-1", name="write_file", arguments={"file_path": str(target), "content": "ok\n"})]),
            LLMResponse(content="Done."),
        ]),
        tools=[WriteFileTool()],
        workspace=target.parent,
    )
    trace = runner.create_trace("Write a result.", agent.llm.model, "test", target.parent)
    manager._start(trace, agent, resume=False)

    deadline = time.monotonic() + 3
    while not manager.runs[trace.run_id].pending and time.monotonic() < deadline:
        time.sleep(0.02)
    approval_id = next(iter(manager.runs[trace.run_id].pending))
    manager.decide(trace.run_id, approval_id, approved=True)
    manager.runs[trace.run_id].thread.join(timeout=5)

    assert trace.status == "completed"
    assert target.read_text(encoding="utf-8") == "ok\n"
    assert "approval.requested" in [event.type for event in trace.events]
    checkpoints = [event for event in trace.events if event.type == "checkpoint.created"]
    assert checkpoints and checkpoints[0].data["workspace_copied"] is True


def test_skill_registry_requires_activation_before_resolution(tmp_path):
    runner = AgentLabRunner(TraceStore(tmp_path / "runs"))
    draft = Skill(
        name="fix-test",
        description="Repair a focused failing test.",
        triggers=["failing test"],
        instructions="Read the test before editing.",
        allowed_tools=["read_file", "edit_file", "bash"],
    )
    runner.skills.save(draft)

    assert runner.skills.resolve("repair a failing test") is None
    runner.skills.activate("fix-test")
    assert runner.skills.resolve("repair a failing test").name == "fix-test"


def test_demo_run_can_fork_from_a_checkpoint(tmp_path):
    manager = RunManager(AgentLabRunner(TraceStore(tmp_path / "runs")))
    parent = manager.start_demo()
    managed = manager.runs[parent.run_id]
    deadline = time.monotonic() + 5

    while parent.status == "running" and time.monotonic() < deadline:
        for approval_id in list(managed.pending):
            manager.decide(parent.run_id, approval_id, approved=True)
        time.sleep(0.02)
    managed.thread.join(timeout=5)
    checkpoint = next(event for event in parent.events if event.type == "checkpoint.created")

    branch = manager.fork(parent.run_id, checkpoint.data["checkpoint_id"])
    branch_managed = manager.runs[branch.run_id]
    branch_managed.thread.join(timeout=5)

    assert parent.status == "completed"
    assert branch.status == "completed"
    assert branch.source == "branch"
    assert Path(branch.workspace).is_dir()


def test_trajectory_learner_creates_reviewable_draft(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLAB_SKILL_MIN_RUNS", "3")
    runner = AgentLabRunner(TraceStore(tmp_path / "runs"))
    for index in range(3):
        trace = RunTrace(task="repair a failing Python test", model="test-model")
        trace.add("tool.completed", {"name": "read_file", "result": "source"})
        trace.add("tool.completed", {"name": "edit_file", "result": "Edited file"})
        trace.add("tool.completed", {"name": "bash", "result": "1 passed"})
        trace.add("test.evidence", {"passed": True})
        trace.finish(f"done {index}")
        runner.store.save(trace)

    proposals = runner.skill_learner.learn()

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.status == "draft"
    assert proposal.origin == "trajectory-learner"
    assert len(proposal.evidence_run_ids) == 3
    assert "edit_file" in proposal.allowed_tools


def test_adapter_registry_exposes_corecoder_capabilities(tmp_path):
    runner = AgentLabRunner(TraceStore(tmp_path / "runs"))

    adapters = runner.adapters.list()

    assert adapters == [{
        "name": "corecoder",
        "display_name": "CoreCoder",
        "capabilities": ["live-events", "approval", "checkpoint", "branch", "skills", "cost"],
        "installed": True,
    }]


def test_trace_redacts_credential_shaped_error_text():
    error = "AuthenticationError: Incorrect API key provided: sk-f4f5secretvalue. Bearer abc.def token=othersecret"

    redacted = _clip(error)

    assert "secretvalue" not in redacted
    assert "othersecret" not in redacted
    assert "sk-[redacted]" in redacted
