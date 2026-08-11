# CoreCoder 源码闯关手册

目标：用 3 到 5 小时读懂并能改造这个 coding agent。完成后，你不只是知道
每个文件做什么，而是能从头讲出一次请求如何变成工具调用、文件修改和最终回答。

项目的运行链路：

```text
CLI -> Config -> Agent -> LLM -> tool call(s) -> tool result(s) -> Agent
                         ^                                      |
                         +-------------- messages --------------+
```

## 规则

1. 每关按“先预测 -> 读代码 -> 跑验证 -> 写下答案”的顺序进行。先读
   `article/` 会跳过最有价值的推理过程。
2. 通过标准是提交物或命令输出，不是“感觉看懂了”。把答案写在本文件末尾的
   `通关记录` 中，或建一个自己的 `notes.md`。
3. 每关最多卡 25 分钟；超时后才阅读对应的文章，再用自己的话重做答案。
4. 不需要 API Key。第 0 关的 demo 使用 `ScriptedLLM`，其余关卡主要使用测试。
5. 最终改造请在自己的 fork 或分支中做，避免把练习代码混入最小核心。

## 第 0 关：让它活起来（10 分钟）

**目标**：看见完整的 agent 回合，而非从 README 开始背概念。

1. 先读 `corecoder/demo.py`，只看 `_script()` 里的工具调用序列，预测它会创建和
   修改哪些文件。
2. 安装开发依赖后执行：

```powershell
py -3 -m pip install -e ".[dev]"
py -3 -m corecoder --demo
py -3 -m pytest tests/test_demo.py -q
```

**通关提交**：写出 demo 中 LLM 的回合数、调用过的工具顺序，以及最终产物。解释
为什么它无需联网或 API Key。

**解锁**：`article/00-index.md` 和 `article/01-the-loop.md`。

## 第 1 关：画出 agent 心跳（25 分钟）

**目标**：读懂 `corecoder/agent.py`，它是整个项目的控制中心。

1. 不运行代码，手画这条历史：用户输入 -> 有两个 tool calls 的 assistant 消息 -> 两条
   tool 消息 -> 最终 assistant 消息。标明每一步是谁 append 到 `messages` 的。
2. 在 `chat()` 中找出三个退出/中断路径：正常无工具调用、达到 `max_rounds`、
   `KeyboardInterrupt`。
3. 用 `tests/test_core.py` 中的 `test_interrupt_backfills_missing_tool_replies` 验证你的判断。

**通关提交**：用不超过 8 行伪代码重写 `Agent.chat()`；再回答：为什么 Ctrl+C 后还要给
每个未完成调用补一条 `tool` 消息？

**加分**：解释并行调用虽然乱序完成，为什么写回消息历史仍按模型给出的调用顺序。

## 第 2 关：工具契约与编辑闭环（30 分钟）

**目标**：理解“模型能做事”只来自一组 JSON schema 和可执行工具。

阅读顺序：`tools/base.py` -> `tools/__init__.py` -> `tools/read.py` ->
`tools/edit.py` -> `tools/write.py` -> `tools/grep.py` -> `tools/glob_tool.py`。

任务：

1. 对任意工具写出它的 `name`、输入参数和返回值如何经过 `_tool_schemas()` 和
   `_exec_tool()` 回到模型。
2. 用 `EditFileTool` 的三种输入预测结果：`old_string` 为 0 次、1 次、2 次匹配。
3. 运行：

```powershell
py -3 -m pytest tests/test_tools.py -q
```

**通关提交**：解释为什么 `edit_file` 比“让模型按行号打补丁”可靠；同时指出它不解决的
一个问题（例如并发写同一文件、路径授权或恶意模型）。

**解锁**：`article/02-tools.md`。

## 第 3 关：安全不是一句 prompt（25 分钟）

**目标**：区分提示词约束、工具约束和真正的沙箱。

阅读 `tools/bash.py`，完成下列判断，再用已有测试核对：

1. 为什么 `rm -rf /` 和 `curl ... | sh` 会被拦截？正则黑名单的固有限制是什么？
2. 为什么命令输出保留头部和尾部？这如何影响后续模型判断？
3. 为什么工作目录放在 `threading.local()` 而不是模块级变量？

**通关提交**：为一个不可信任务环境写出你的升级方案，必须包含“进程/文件系统隔离”、
“网络策略”和“资源上限”三项；明确说明当前实现只是防误操作，不是安全边界。

**解锁**：`article/02-tools.md` 的 bash 小节。

## 第 4 关：把流切片拼回一次调用（35 分钟）

**目标**：读懂最大的模块 `corecoder/llm.py`，尤其是流式 tool call 的状态累积。

1. 追踪 `LLM.chat()`：文本增量进 `content_parts`，工具增量按 `index` 放进 `tc_map`，
   最后才 `json.loads()` 成 `ToolCall`。
2. 手工模拟三段 delta：第一段含 id/name，后两段分别含 `{"file_path": "a` 和
   `.py"}`。写出每一段后的 `tc_map` 与最终参数。
3. 找出哪类异常会重试，哪类 4xx 会直接失败；说明为什么 `stream_options` 只在
   `BadRequestError` 时移除。

**通关提交**：画出 stream -> `LLMResponse` 的数据流，并解释 token 成本如何累计。运行
`py -3 -m pytest tests/test_litellm.py -q` 验证 LiteLLM 的平行实现。

**解锁**：`article/03-llm-and-cost.md`。

## 第 5 关：上下文濒临爆炸时（30 分钟）

**目标**：掌握 `corecoder/context.py` 的三层退让，而不是把压缩误解为“删旧消息”。

1. 写出 50%、70%、90% 阈值各自触发的动作，以及是否会调用模型。
2. 解释 `_safe_split()` 为什么从边界向前退到非 `tool` 消息；错误的切分会违反什么 API
   协议？
3. 阅读 `_get_summary()` 的 LLM 失败回退路径，列出回退摘要会保留和丢失的信息。

**通关提交**：用 6 条消息构造一个“assistant 发起工具调用，随后有 tool 回复”的例子，
给出一个合法切分点和一个非法切分点。运行 `tests/test_core.py` 中两个 context 相关测试。

**解锁**：`article/04-context.md`。

## 第 6 关：并发和子 agent（25 分钟）

**目标**：分清“并行工具”与“子 agent”这两层并发/隔离。

阅读 `agent.py` 的 `_exec_tools_parallel()` 和 `tools/agent.py`，回答：

1. 两个独立工具调用如何并行执行，结果如何保持原顺序？
2. 子 agent 复用了父 agent 的哪些东西，又隔离了哪些东西？
3. 它为什么不能递归派子 agent？最大轮数和输出长度如何受限？

**通关提交**：为“扫描整个仓库并报告风险”设计一个父/子 agent 分工，说明为什么让子
agent 直接写代码会有额外风险。

**解锁**：`article/05-parallel-and-subagents.md`。

## 第 7 关：从库到终端产品（25 分钟）

**目标**：把核心循环和真实用户入口连起来。

阅读顺序：`config.py` -> `prompt.py` -> `session.py` -> `cli.py`。

任务：

1. 写出配置优先级：默认值、`.env`/环境变量、CLI 参数分别在哪里生效。
2. 找到 `/tokens`、`/compact`、`/save`、`/diff` 对应的状态来源。
3. 用 `../../etc/passwd`、`..\\..\\secret` 两个输入，手推 `_normalize_session_id()` 的结果；
   再解释 `_session_path()` 的父目录检查。

**通关提交**：画出 `corecoder -p "..."` 和 REPL 输入各自如何进入 `Agent.chat()`，再运行：

```powershell
py -3 -m pytest tests/test_session.py -q
```

**解锁**：`article/06-session-and-cli.md`。

## 最终 Boss：Fork 一个有边界的能力（60-90 分钟）

选一项实现，并为它新增至少 2 个测试。不要只改 prompt。

1. **工具路线**：实现一个只读 `git_status` 工具，接入注册表和系统提示词；处理没有 Git、
   非仓库、超长输出三种情况。
2. **可靠性路线**：给 `LLM` 加总美元预算，超过预算后停止下一轮模型请求，并保留可读错误。
3. **安全路线**：给 `write_file` 和 `edit_file` 增加可配置的允许根目录，拒绝逃逸路径。
4. **体验路线**：给 `/save` 增加命名会话或给 `/sessions` 增加更稳定的时间排序。

**Boss 通关标准**：`py -3 -m pytest tests/ -q` 全绿；能用“需求 -> 入口 -> 状态 -> 边界条件
-> 测试”五句话讲清你的改动；最后阅读 `article/07-build-your-own.md`，比较作者建议和你的取舍。

## 通关记录模板

```markdown
### 第 N 关
- 预测：
- 证据（命令、测试名或代码位置）：
- 我的答案：
- 一个仍然不确定的问题：
```

## 建议节奏

第一天先完成 0-4 关，形成 agent 的“请求循环 + 工具协议 + 流式模型 + 上下文”主骨架；
第二天完成 5-7 关和 Boss。每关提交给我你的通关记录，我会只根据你的答案追问一两个
关键边界，确认理解后再发下一关提示。
