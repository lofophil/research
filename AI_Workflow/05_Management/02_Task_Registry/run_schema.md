# 运行记录格式（AI Workflow 4）

> 科研论文的记录在 `06_AI_Paper/runs/<编号>.json`，带有 `flow: paper`。它没有 `cursor`；每一步各有状态（另有 `revise` 要求修改、`blocked` 问你、`need` 等账号），`hold` 是等待额度或网站的时间，`parts` 是分开处理的数据组，`legacy` 是接管旧任务时沿用的文件。转入 AI Paper 的旧记录移到 `runs/moved/`。

每次运行一个 JSON 文件：`05_Management/02_Task_Registry/runs/<运行编号>.json`，由引擎 `pipeline.py` 加锁读写（`.lock` 为短锁，`.runner` 为执行进程锁）。请不要手改；需要干预时用工作台或 `pipeline.py` 命令。

| 字段 | 含义 |
|---|---|
| `id` | 运行编号，`<线>-<年月日>-<时分秒>`，如 `R-20261219-143005` |
| `line` / `line_name` | `R` 科研论文、`S` Windows 软件、`E` 课程视频 |
| `project` / `project_name` | 项目目录与显示名，项目登记在 `projects.json` |
| `direction` | Phil 写的问题与产品目标（原文） |
| `status` | `QUEUED` 排队 → `RUNNING` 运行 → `WAITING_H1` / `WAITING_H2` 等 Phil → `ACCEPTED` 已验收；另有 `PAUSED` 暂停、`BLOCKED` 需要决定、`CANCELLED` 已终止 |
| `cursor` | 下一个要执行的步骤序号（对应 `order`） |
| `order` | 本线全部步骤编号，顺序同 agents.json |
| `steps.<步骤>` | `status`（pending / running / done / failed / waiting）、`attempts`、`provider`（claude / codex / local）、`started` / `ended` / `seconds`、`summary`、`outputs`（实际文件、SHA-256、字节数）、`problems`（自动检查未通过的原因）、`verdict`（审查结论）、`previous`（返工前一版的摘要） |
| `rounds.<审查步骤>` | 该审查已触发的返工轮数 |
| `feedback.<步骤>` | 待处理的返工意见（来自审查角色、C00 自动检查或 Phil），处理完成后清除 |
| `gates.H1/H2` | Phil 的决定：`state`、`time`、`note` |
| `revisions` | 每次修订的 `time`、`note`、`restart` 和上一版的 `publish`；`before` 是修订前的步骤状态，只在修订进行中保留，放弃时用来恢复 |
| `answer` | Phil 对「需要你决定」的答复，C04 读取并安排后清除 |
| `acting` / `swap` | 正在执行的角色、平台和模型 / 该角色已更换，等待停止当前执行 |
| `decisions` | Phil 写过的全部意见（H1/H2 的批准、退回与修订，以及对「需要你决定」的答复），最近 10 条写入后面每一步的提示 |
| `discussion` / `talk` | H1 讨论区的对话（`by`、`text`、`proposal`、`time`）/ 正在回答的标记 |
| `references` | Phil 添加的参考资料（`name`、`path`、`sha256`、`time`），写入后面每一步的提示 |
| `models` | 最近一次启动时检索到的两个平台的模型、推理强度和 CLI 版本；每步实际使用的模型在 `steps.*.model` |
| `open_issues` | 审查轮次用尽后保留的非阻断问题，H2 时展示给 Phil |
| `resume_at` | 因额度用尽暂停时的自动继续时间；没有这一项就不会自动继续 |
| `waiting_for` | 自动继续的原因：`quota` 额度，`network` 数据网站暂时不可用 |
| `need` | 下载前需要 Phil 提供的账号或文件；账号全部绑定后自动继续 |
| `skip_data` | Phil 决定不使用的账号或文件 |
| `download` | 下载进度：完成数、总数、GB、平均速度 |
| `limited_until` | 平台提示的额度恢复时间，未给出时为空 |
| `limited` | 最近一次额度用尽的平台与时间（5 小时内普通步骤优先换平台） |
| `history` | 事件记录（最多 600 条） |
| `steps.*.check / unchecked` | Claude Code 对 Codex 产物的复核结论 / 已完成但还没复核的结果 |
| `steps.*.cross_to / cross_from` | 交叉修改：下一版由谁做、上一版由谁做 |
| `diagnosis` / `diagnosed` | C04 的诊断结论与已自动重做次数 |
| `usage` / `usage_log` | 本次运行的调用次数、耗时、token 与逐次明细 |
| `publish` | H2 批准的发布计划：各渠道冻结内容、状态（PENDING / SENDING / SCHEDULED / SUBMITTED / ONLINE / FAILED / UNKNOWN）、每日数据与复盘 |
| `runner` | 执行进程 pid 与心跳；心跳超过 3 分钟视为中断，可在工作台点「继续」 |

## 智能体写的两种报告

制作步骤：`<项目>/10_Quality_Control/<运行编号>/steps/<步骤>.json`

```json
{"status": "done", "summary": "做了什么、结果如何", "outputs": ["产物路径"],
 "commands": [{"cmd": "dotnet test", "exit": 0}], "open_issues": ["遗留问题"]}
```

审查步骤：`<项目>/10_Quality_Control/<运行编号>/verdicts/<步骤>.json`

```json
{"verdict": "revise", "score": 6, "summary": "一句话结论",
 "issues": [{"severity": "major", "step": "manuscript", "detail": "讨论部分缺少局限性"}],
 "rework": "manuscript", "checked": ["实际打开或运行过的文件与命令"]}
```

旧尝试的报告会改名为 `<步骤>.a<n>.json` 保留。每次调用的完整提示与智能体最后回复在 `<项目>/12_Logs/<运行编号>/agents/`。

## 其他登记文件

- `projects.json`：三条线的项目清单（工作台「新建项目」会追加，并按编号建立 00–12 类型目录）。
- `settings.json`：自动同步开关（`github_sync`）、平台开关、额度切换、每个角色的长期要求、模型（`role_provider`，如 `claude`、`claude:sonnet`）与交叉验证方式（`role_cross`：off / fix / check）（工作台「角色团队」「模型与环境」页面修改）。
