# AgentLab v0.2

AgentLab is a local control console for CoreCoder. It records visible model
responses and tool activity, streams runs into the browser, pauses side-effect
tools for approval, creates branchable checkpoints, compares runs, and applies
versioned Skills with restricted tool access.

## Run

```powershell
uv sync --extra dev
uv run corecoder-lab
```

Open `http://127.0.0.1:8765`. The service binds only to the local loopback
interface. Click **Run demo**, approve each write or shell action, and watch
the timeline update while the real CoreCoder loop runs.

For a live model run, configure CoreCoder before starting AgentLab:

```powershell
$env:OPENAI_API_KEY = "..."
$env:CORECODER_MODEL = "gpt-5.4-mini"
uv run corecoder-lab
```

Tasks execute in the server working directory. The browser requests approval
for `bash`, `write_file`, `edit_file`, and sub-agent calls. Read-only tools run
without pausing. A request expires after 300 seconds by default; configure a
different value with `AGENTLAB_APPROVAL_TIMEOUT`.

## Live Run Lifecycle

```text
POST run -> receive run_id immediately -> SSE timeline events
  -> approval.requested -> user approves/rejects
  -> checkpoint.created after each tool round
  -> run.finished -> portable JSON trace
```

The trace store defaults to `.agentlab/runs`. Checkpoint contexts and workspace
copies live alongside it under `.agentlab/checkpoints`; branch workspaces are
cloned into `.agentlab/branches`. Use `AGENTLAB_HOME` or `--trace-dir` to move
the store.

## Checkpoints and Branches

Select a **Checkpoint** event and choose **Fork from checkpoint**. AgentLab
copies the saved workspace rather than restoring over the original project,
then resumes the saved message history in that branch directory. A live branch
can use the configured model or a model name entered in the fork prompt.

Snapshots exclude `.git`, virtual environments, dependency directories, and
AgentLab's own files. They capture filesystem state only: external API calls,
network effects, and database changes cannot be undone by a branch.

## Skills

The **Skills** panel creates a draft containing triggers, instructions, allowed
tools, and verification criteria. Drafts are inert. Activate one explicitly;
AgentLab then auto-matches its triggers or lets the user select it for a run.

Skills restrict the tool list supplied to the CoreCoder Agent. They are
procedural policies, not arbitrary Python code loaded into the runtime.

## Compare

Select a second run in the top bar to compare model, status, event count, tool
count, test evidence, checkpoints, and final result. This is a run-level
comparison; detailed semantic diffing of trajectories is a future extension.

## Verification

```powershell
uv run pytest tests/ -q --basetemp .test-tmp
uv run ruff check corecoder tests
```
