"""Core agent loop.

This is the heart of CoreCoder.  The pattern is simple:

    user message -> LLM (with tools) -> tool calls? -> execute -> loop
                                      -> text reply? -> return to user

It keeps looping until the LLM responds with plain text (no tool calls),
which means it's done working and ready to report back.
"""

import concurrent.futures
import inspect
import os
import threading
import time
from pathlib import Path

from .context import ContextManager
from .llm import LLM
from .prompt import system_prompt
from .tools import create_default_tools
from .tools.agent import AgentTool
from .tools.base import Tool


class Agent:
    _workspace_lock = threading.RLock()

    def __init__(
        self,
        llm: LLM,
        tools: list[Tool] | None = None,
        max_context_tokens: int = 128_000,
        max_rounds: int = 50,
        instructions: str = "",
        workspace: str | Path | None = None,
    ):
        self.llm = llm
        self.tools = tools if tools is not None else create_default_tools()
        self.workspace = Path(workspace or os.getcwd()).expanduser().resolve()
        self._tool_by_name = {t.name: t for t in self.tools}
        self.messages: list[dict] = []
        self.context = ContextManager(max_tokens=max_context_tokens)
        self.max_rounds = max_rounds
        self._system = system_prompt(self.tools, str(self.workspace))
        if instructions:
            self._system += f"\n# Active skill\n{instructions.strip()}\n"

        # wire up sub-agent capability
        for t in self.tools:
            if isinstance(t, AgentTool):
                t._parent_agent = self

    def _full_messages(self) -> list[dict]:
        return [{"role": "system", "content": self._system}] + self.messages

    def _tool_schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools]

    def chat(self, user_input: str, on_token=None, on_tool=None, on_event=None, on_approval=None, on_checkpoint=None) -> str:
        """Process one user message. May involve multiple LLM/tool rounds."""
        self.messages.append({"role": "user", "content": user_input})
        self._emit_event(on_event, "input.received", {"content": user_input})
        return self._run(on_token, on_tool, on_event, on_approval, on_checkpoint)

    def resume(self, on_token=None, on_tool=None, on_event=None, on_approval=None, on_checkpoint=None) -> str:
        """Continue an existing conversation without appending another user turn."""
        if not self.messages:
            raise ValueError("Cannot resume an empty agent history")
        self._emit_event(on_event, "run.resumed", {"message_count": len(self.messages)})
        return self._run(on_token, on_tool, on_event, on_approval, on_checkpoint)

    def _run(self, on_token=None, on_tool=None, on_event=None, on_approval=None, on_checkpoint=None) -> str:
        """Run tool/model rounds for a new or restored message history."""
        with self._workspace_lock:
            previous = os.getcwd()
            os.chdir(self.workspace)
            try:
                return self._run_in_workspace(on_token, on_tool, on_event, on_approval, on_checkpoint)
            finally:
                os.chdir(previous)

    def _run_in_workspace(self, on_token=None, on_tool=None, on_event=None, on_approval=None, on_checkpoint=None) -> str:
        """Run tool/model rounds while the agent's workspace is the current directory."""
        self.context.maybe_compress(self.messages, self.llm)

        for round_number in range(1, self.max_rounds + 1):
            self._emit_event(on_event, "model.requested", {"round": round_number})
            resp = self.llm.chat(
                messages=self._full_messages(),
                tools=self._tool_schemas(),
                on_token=on_token,
            )
            self._emit_event(on_event, "model.responded", {
                "round": round_number,
                "content": resp.content,
                "tool_calls": [
                    {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                    for tc in resp.tool_calls
                ],
            })

            # no tool calls -> LLM is done, return text
            if not resp.tool_calls:
                self.messages.append(resp.message)
                self._emit_event(on_event, "run.completed", {
                    "round": round_number,
                    "content": resp.content,
                })
                return resp.content

            # tool calls -> execute (parallel when multiple, like Claude Code's
            # StreamingToolExecutor which runs independent tools concurrently)
            self.messages.append(resp.message)

            try:
                if len(resp.tool_calls) == 1:
                    tc = resp.tool_calls[0]
                    if on_tool:
                        on_tool(tc.name, tc.arguments)
                    self._emit_event(on_event, "tool.requested", self._tool_event_data(tc))
                    result = self._exec_one_with_approval(tc, on_event, on_approval)
                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    })
                else:
                    # parallel execution for multiple tool calls
                    results = self._exec_tools_parallel(resp.tool_calls, on_tool, on_event, on_approval)
                    for tc, result in zip(resp.tool_calls, results):
                        self.messages.append({
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": result,
                        })
            except KeyboardInterrupt:
                # Ctrl+C mid-execution would leave the assistant tool_calls
                # message without replies, poisoning the next request; backfill
                self._answer_pending_tool_calls(resp.tool_calls)
                raise

            # compress if tool outputs are big
            self.context.maybe_compress(self.messages, self.llm)
            if on_checkpoint:
                on_checkpoint({"round": round_number, "messages": self.messages})

        result = "(reached maximum tool-call rounds)"
        self._emit_event(on_event, "run.completed", {"reason": "max_rounds", "content": result})
        return result

    @staticmethod
    def _tool_event_data(tc) -> dict:
        return {"tool_call_id": tc.id, "name": tc.name, "arguments": tc.arguments}

    @staticmethod
    def _emit_event(on_event, event_type: str, data: dict):
        """Emit optional runtime telemetry without coupling Agent to a UI."""
        if on_event:
            on_event(event_type, data)

    def _exec_tool(self, tc) -> str:
        """Execute a single tool call, returning the result string."""
        tool = self._tool_by_name.get(tc.name)
        if tool is None:
            return f"Error: unknown tool '{tc.name}'"
        # validate arguments first so a TypeError raised *inside* the tool isn't
        # mislabelled as a bad-arguments error from the caller
        try:
            inspect.signature(tool.execute).bind(**tc.arguments)
        except TypeError as e:
            return f"Error: bad arguments for {tc.name}: {e}"
        try:
            return tool.execute(**tc.arguments)
        except Exception as e:  # noqa: BLE001 - tools must return failures to the model
            return f"Error executing {tc.name}: {e}"

    def _exec_one_with_approval(self, tc, on_event=None, on_approval=None) -> str:
        if on_approval and not on_approval(tc.name, tc.arguments):
            result = "Blocked by AgentLab approval policy."
            self._emit_event(on_event, "tool.completed", {
                **self._tool_event_data(tc), "result": result, "duration_ms": 0,
            })
            return result
        started = time.perf_counter()
        self._emit_event(on_event, "tool.started", self._tool_event_data(tc))
        result = self._exec_tool(tc)
        self._emit_event(on_event, "tool.completed", {
            **self._tool_event_data(tc),
            "result": result,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        })
        return result

    def _exec_tools_parallel(self, tool_calls, on_tool=None, on_event=None, on_approval=None) -> list[str]:
        """Run multiple tool calls concurrently using threads.

        This is inspired by Claude Code's StreamingToolExecutor which starts
        executing tools while the model is still generating.  We simplify to:
        when the model returns N tool calls at once, run them in parallel.
        """
        for tc in tool_calls:
            if on_tool:
                on_tool(tc.name, tc.arguments)
            self._emit_event(on_event, "tool.requested", self._tool_event_data(tc))

        def execute_and_trace(tc):
            started = time.perf_counter()
            self._emit_event(on_event, "tool.started", self._tool_event_data(tc))
            result = self._exec_tool(tc)
            self._emit_event(on_event, "tool.completed", {
                **self._tool_event_data(tc),
                "result": result,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            })
            return result

        approved = {}
        for tc in tool_calls:
            approved[tc.id] = not on_approval or on_approval(tc.name, tc.arguments)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {tc.id: pool.submit(execute_and_trace, tc) for tc in tool_calls if approved[tc.id]}
            results = []
            for tc in tool_calls:
                if approved[tc.id]:
                    results.append(futures[tc.id].result())
                else:
                    result = "Blocked by AgentLab approval policy."
                    self._emit_event(on_event, "tool.completed", {
                        **self._tool_event_data(tc), "result": result, "duration_ms": 0,
                    })
                    results.append(result)
            return results

    def _answer_pending_tool_calls(self, tool_calls):
        """Backfill a tool reply for every call that didn't get one.

        OpenAI-compatible APIs reject a request where an assistant message has
        tool_calls without a matching tool reply for each id, so this keeps the
        history valid when execution is interrupted partway through.
        """
        answered = {m.get("tool_call_id") for m in self.messages if m.get("role") == "tool"}
        for tc in tool_calls:
            if tc.id not in answered:
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": "[interrupted]",
                })

    def reset(self):
        """Clear conversation history."""
        self.messages.clear()
