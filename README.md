# CoreCoder AgentLab

一个本地运行的 coding agent 控制台。它使用真实的 CoreCoder `Agent` 和你自己的模型 API，
在网页中实时展示工具调用、文件 diff、测试证据与成本；对写文件和执行命令暂停审批；并可从
checkpoint 创建隔离分支、比较 run、加载受限 Skill。

> 这是基于 [he-yufeng/CoreCoder](https://github.com/he-yufeng/CoreCoder) 的 MIT 派生项目。
> 原项目提供了小而可读的 coding agent 引擎；AgentLab 在其上增加运行控制、可观测性和
> 可复盘能力。请保留原始 [LICENSE](LICENSE) 与归属说明。

## 它能做什么

```text
网页提交任务
  -> 真实 CoreCoder Agent 调用模型与工具
  -> SSE 实时推送模型响应、工具调用和工具结果
  -> 写文件 / shell / 子 agent 前等待人工批准
  -> 文件 diff、测试输出、token 与成本写入本地 trace
  -> 每个工具回合保存 checkpoint
  -> 从 checkpoint 克隆独立工作区后继续运行或换模型比较
```

- **实时运行控制**：不必等任务结束，工具事件会逐步显示在时间线中。
- **人工审批**：`write_file`、`edit_file`、`bash`、子 agent 默认停在审批点；只读工具直接运行。
- **证据优先**：文件 diff、命令输出和测试证据是一等事件，不只显示模型最后的回答。
- **本地 checkpoint 与分叉**：分叉复制保存的工作区，原项目目录不会被 checkpoint 恢复覆盖。
- **run 比较**：比较模型、状态、工具数量、测试证据和 checkpoint 数量。
- **版本化 Skill**：Skill 由触发词、流程约束、允许工具和验收标准组成；草案必须显式启用。
- **本地优先**：trace、checkpoint、Skill 都保存在 `.agentlab/`，不会上传到第三方。

## 环境要求

- Python 3.10+，推荐通过 [uv](https://docs.astral.sh/uv/) 管理环境。
- 一个支持 OpenAI 兼容接口的模型 API，或本地 Ollama。

## 快速开始

在仓库根目录执行：

```powershell
uv sync --extra dev
uv run corecoder-lab
```

打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)，点击 **Run demo**。Demo 不需要 API Key，
会真实写入临时文件、编辑实现并运行验证；每个写入和验证操作需要在网页批准。

服务默认仅监听 `127.0.0.1`，不会暴露到局域网或公网。

## 使用自己的 API

先建议在空目录启动 AgentLab，避免真实任务直接修改源码仓库：

```powershell
cd "D:\Documents\New project\CoreCoder-main"
uv sync --extra dev

New-Item -ItemType Directory -Force "..\agentlab-playground"
Set-Location "..\agentlab-playground"

$env:OPENAI_API_KEY = "你的 API Key"
$env:CORECODER_MODEL = "gpt-5.4-mini"

& "..\CoreCoder-main\.venv\Scripts\corecoder-lab.exe"
```

浏览器中输入一个低风险任务，例如：

```text
只在当前目录工作。创建 hello.py，打印 AgentLab works，运行它并报告结果。
```

确认网页审批面板中的路径和命令后，再点击批准。

OpenAI 兼容服务示例：

```powershell
$env:OPENAI_API_KEY = "你的 Key"
$env:OPENAI_BASE_URL = "https://api.deepseek.com"
$env:CORECODER_MODEL = "deepseek-chat"
& "..\CoreCoder-main\.venv\Scripts\corecoder-lab.exe"
```

也支持通过 `.env` 配置上述变量；`.env` 已被 `.gitignore` 忽略，不能上传到 GitHub。

## 网页工作流

1. **Run demo / Run task**：创建一个新的 run，网页立即得到 `run_id`，时间线通过 SSE 持续更新。
2. **Approval required**：选择该事件，检查工具名、参数和路径，批准或拒绝。
3. **Checkpoint**：每个完成的工具回合会创建 checkpoint。选择它并点击 **Fork from checkpoint**。
4. **Branch**：分叉在 `.agentlab/branches/` 创建独立工作区；可输入另一模型名称继续运行。
5. **Compare**：从顶部下拉框选择第二个 run，对比最终结果与执行指标。
6. **Skills**：创建 draft，确认工具权限和流程后 Activate。激活的 Skill 才能自动匹配或被任务选择。

## 跨框架 Adapter

AgentLab 定义了稳定的公共事件契约：模型请求/响应、工具请求/完成、审批、checkpoint、diff、
测试证据与 run 结束。`CoreCoderAdapter` 是第一个内置且可执行的 Adapter。

其他框架接入时只需要实现 `corecoder/adapters.py` 中的 `AgentAdapter`，把其公开事件映射到
AgentLab 事件契约；不需要暴露模型隐藏思维链。当前版本不会假装已经原生执行 Hermes、
LangGraph 或 OpenAI Agents SDK，它们需要各自的执行 bridge 才能成为可运行 Adapter。

## 自动 Skill 候选学习

在 Skills 面板点击 **Learn from runs**。学习器会扫描本地成功 run：当至少三条 run 具有相同的
工具完成序列且没有错误事件时，生成一个带证据 run ID 的 draft Skill。

```text
重复成功轨迹 -> 相同工具序列 -> draft Skill -> 人工检查 -> Activate
```

学习器从任务文本抽取触发词，并从真实工具序列生成允许工具和验证要求。它不会修改模型权重，
不会自动启用 Skill，也不会扩大任何工具权限。当前的候选归纳是确定性的本地算法；后续可以在
人工批准前接入 LLM，对 draft 的名称和流程文字做更精细的整理。

## 本地网页性能测试

先运行离线 Demo，验证最小基线：

1. 打开 Chrome/Edge 开发者工具的 **Network** 面板。
2. 点击 **Run demo**，应看到一个保持连接的 `events` 请求，响应类型为 `text/event-stream`。
3. 依次批准 `write_file`、`edit_file` 和 `bash`。时间线应在每次批准后立即新增事件，而不是等到任务结束。
4. 打开开发者工具 **Performance**，点击录制，再运行一次 Demo；观察点击批准到新增时间线节点的延迟。

建议记录四个指标：

| 指标 | 怎么观察 | 参考目标 |
|---|---|---|
| 首事件时间 | 点击 Run demo 到出现 `Run started` | 本机通常小于 1 秒 |
| 审批响应 | 点击批准到 `Tool started` | 本机通常小于 200 ms |
| checkpoint 时间 | `Tool completed` 到 `Checkpoint` | 小目录通常小于 1 秒 |
| 浏览器渲染 | Performance 面板的长任务 | 不应出现持续超过 50 ms 的脚本任务 |

再用真实 API 在 playground 中跑一个小任务，观察模型调用时间和工具时间。大仓库的主要性能瓶颈
通常不是网页，而是模型响应和 checkpoint 拷贝。默认 checkpoint 上限为 64 MB；可设置：

```powershell
$env:AGENTLAB_MAX_SNAPSHOT_MB = "16"
```

超过上限时 Agent 不会中断，会保留消息 checkpoint，并在时间线记录跳过工作区副本的原因。

## 安全与边界

AgentLab 是本地开发工具，不是安全沙箱。

- `bash` 的危险命令拦截是基础正则保护，不等于容器或系统调用隔离。
- 审批只能帮助你控制本次工具调用，不能撤销已经发生的外部副作用。
- checkpoint 只能恢复消息与文件系统快照，不能回滚数据库、网络请求、第三方 API 或 Git 远端操作。
- 不要把 API Key、`.env`、`.agentlab/` 目录或包含私密工具输出的 trace 提交到 GitHub。
- 当前 Skill 是人工创建、人工启用的受限流程系统；它不会自动从历史 run 中自我进化。

## 开发与验证

```powershell
uv run pytest tests/ -q --basetemp .test-tmp
uv run ruff check corecoder\agent.py corecoder\agentlab.py corecoder\agentlab_web.py tests\test_agentlab.py
```

当前测试覆盖 CoreCoder 原有功能，以及 AgentLab 的 trace、HTTP 页面/API、审批、checkpoint、
demo 分叉和 Skill 激活流程。

## 相关文档

- [AgentLab 详细行为说明](AGENTLAB.md)
- [CoreCoder 中文源码导读](README_CN.md)
- [八篇 CoreCoder 源码文章](article/00-index.md)

## License

MIT。详见 [LICENSE](LICENSE)。
