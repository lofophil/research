# AI Studio 智能体架构说明

版本 4.13.0 · 2026-12-27 · `D:\AI_Workflow`（Windows Server 2022，EPYC 9654，768 GB 内存，RTX 3090）

> **你只做两件事：** 提出问题与产品目标并在 **H1** 确认方向，最后在 **H2** 验收成品并勾选要发布的渠道。中间全部由 AI 角色按流水线自主完成：研究、写作、编码、测试、制作、互相审查、自动返工、发布准备。

> **科研论文已独立为 AI Paper**：自己的角色（R1–R7）、并行流程、界面和运行记录，完整说明见 [06_AI_Paper/README.md](06_AI_Paper/README.md)。
>
> **软件已独立为 AI App**：角色 S1–S6、并行流程、本机编译和测试、界面和运行记录，完整说明见 [07_AI_App/README.md](07_AI_App/README.md)。
>
> **课程已独立为 AI Course**：角色 C1–C6、英文真人短剧、教学画面、本机生成和检查、界面和运行记录，完整说明见 [08_AI_Course/README.md](08_AI_Course/README.md)。
>
> 本文中的旧流水线和旧角色只用于读取旧记录，不再新建任务。密钥、模型调用、发布和每日更新由三边共用，仍以本文为准。

配套文档：[Readme.md](Readme.md)（原则与操作规则）· [工作台使用说明.md](工作台使用说明.md)（可视化界面）· [质量与验收标准](05_Management/04_Quality_Standards/质量与验收标准.md) · [权限矩阵](05_Management/05_Permission_Policies/权限矩阵.md) · [运行记录格式](05_Management/02_Task_Registry/run_schema.md)

---

## 1. 目标

| 你的要求 | 架构中的落实 |
|---|---|
| 三条流程自动化产出成品，成品由我审核 | 科研由 AI Paper 完成，软件由 AI App 完成，课程由 AI Course 完成，每条以 H2 成品验收结束；验收通过才归档到 `11_Products` |
| 我只提出问题与产品目标 | 首页一个输入框；需求分析师 C01 把一句话扩写成立项书和可验收标准 |
| 科研出论文、软件出 Windows 桌面应用、课程出完整主题课程视频 | 每条线的「最终成品」写在 `agents.json → lines.*.product`，验收官 C02 按它核查 |
| 依据三条流程参考 GitHub 设计角色，共享角色共用 | 共享核心 5 个、共享经营 6 个、软件 9 个、课程 11 个；科研 7 个（R1–R7，在 AI Paper 中）；软件新流程 6 个（S1–S6，在 AI App 中）；课程新流程 6 个（C1–C6，在 AI Course 中） |
| 立项书、研究方向书精简 | 科研合并为一份研究方案；软件和课程的立项书集中写核心问题、目标和内容，有字数上限 |
| 指定模块只用 Claude Code，不交叉验证 | C01、B01、S01、E01、E02、E03 的撰写、审查、修改都由 Claude Code 完成（第 6.1 节） |
| 每个角色的模型和交叉验证由我下拉选择 | 工作台「角色团队」每张卡片两个下拉框，选完立即生效，正在执行的步骤也马上换（第 6.1、6.4 节）。下面两行是默认分工 |
| 需要登录的数据由本机程序下载 | 我自己注册并在「数据账号」绑定密钥；AI 只写下载清单，看不到密钥（第 6.6 节） |
| 额度用完后自动继续 | 读取平台给出的恢复时间，到点自动继续（第 6.2 节） |
| Codex 完成的必须由 Claude Code 复核 | 有审查步骤的由 Claude Code 审查；没有审查步骤的，完成后自动加一次复核（第 6.1 节） |
| 始终用推理最强的模型 | 每次启动或继续流程时重新检索两个平台的最强模型再调用（第 6.4 节） |
| 出错必须换模型检查和修改 | 其余步骤：Codex 做的由 Claude Code 改，Claude Code 做的由 Codex 改（改后再由 Claude Code 复核）；两次仍失败由 C04 诊断（第 6.1 节） |
| 接入 Paperclip 与 n8n，明确每一步额度 | Paperclip 管组织、工单与用量看板；n8n 管发布执行、每日效果和每周参考（第 7 节）；每步额度见第 6.2 节 |
| 发布到 YouTube、X、Facebook、Instagram、TikTok、GitHub 代码库和 OzAtlas 网站 | H2 勾选渠道后发布：课程整集直接上传 YouTube，短视频经 Socialync 到其余四个平台，代码与网页经 GitHub（第 8 节） |
| 内容自动更新到 GitHub 和网站 | 每天一次，分三部分：AI Paper 更新科研代码库和网站 Research；AI App 更新软件代码库和网站 Tools；AI Course 更新课程代码库（第 8.1 节）。成品有错时在工作台修订（第 8.2 节） |
| 经营发布作为共享角色 | B01–B06 六个经营角色负责定位、文案、网站页面、渠道、指标和发布准备包 |
| 我只定方向与验收，其他都由 AI 实现 | 只有 H1、H2 两个人工关卡；审查不通过时自动返工，诊断后仍解决不了才请你决定 |

## 2. 设计来源（GitHub）

| 借鉴的项目 | 用在哪里 |
|---|---|
| [FoundationAgents/MetaGPT](https://github.com/FoundationAgents/MetaGPT) | 总体思想 *Code = SOP(Team)*：角色按标准作业流程接力，用结构化文档交接；软件线 PM → 架构师 → 项目经理 → 工程师 |
| [OpenBMB/ChatDev](https://github.com/OpenBMB/ChatDev) | 软件线的设计/编码/测试/文档阶段，制作者与审查者、测试者成对 |
| [bmad-code-org/BMAD-METHOD](https://github.com/bmad-code-org/BMAD-METHOD) | 需求分析师 C01、PM、架构、Scrum Master 拆 story、QA 角色边界 |
| [github/spec-kit](https://github.com/github/spec-kit) · [obra/superpowers](https://github.com/obra/superpowers) | 先写可验证规格（AC 编号），测试用例在开发前独立设计，完成前必须实测 |
| [SakanaAI/AI-Scientist-v2](https://github.com/SakanaAI/AI-Scientist-v2) | 科研线：构思与新颖性检查、实验管理、逐节撰写论文、自动审稿与图表视觉审查 |
| [SamuelSchmidgall/AgentLaboratory](https://github.com/SamuelSchmidgall/AgentLaboratory) | 科研线：PI / 博士后 / 博士 / ML 工程师分工，文献综述 → 实验 → 报告 |
| [HKUDS/AI-Researcher](https://github.com/HKUDS/AI-Researcher) · [Technion-Kishony-lab/data-to-paper](https://github.com/Technion-Kishony-lab/data-to-paper) | 研究全流程评估；论文中每个数字可回溯到代码与数据 |
| [stanford-oval/storm](https://github.com/stanford-oval/storm) · [langchain-ai/open_deep_research](https://github.com/langchain-ai/open_deep_research)（已归档） | 文献综述员与知识研究员：多视角检索、提纲、带引用长文 |
| [HKUDS/ViMax](https://github.com/HKUDS/ViMax) · [HBAI-Ltd/Toonflow-app](https://github.com/HBAI-Ltd/Toonflow-app) | AI 短剧流水线：编剧 → 分镜导演 → 美术/角色设定 → 生成 → 一致性质检 |
| [showlab/Code2Video](https://github.com/showlab/Code2Video) · [TIGER-AI-Lab/TheoremExplainAgent](https://github.com/TIGER-AI-Lab/TheoremExplainAgent) | 课程线：Planner / Coder / Critic 用 Manim 代码生成教学动画，学习者测验评估 |
| [harry0703/MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) | 配音 → 字幕 → 素材 → FFmpeg 合成 |
| [msitarzewski/agency-agents](https://github.com/msitarzewski/agency-agents) · [contains-studio/agents](https://github.com/contains-studio/agents) | 共享经营角色：品牌定位、内容、增长、发布、分析；验收官的“现实核查”思路 |
| [googleapis/release-please](https://github.com/googleapis/release-please) | 版本号、发布说明、候选与正式发布分离 |
| [paperclipai/paperclip](https://github.com/paperclipai/paperclip) | AI 公司组织架构：作为组织图、工单与用量看板接入（第 7 节） |

每周一由 [weekly_github.py](00_Platform/07_System_Configuration/weekly_github.py) 检查这些仓库的活跃度与许可，报告写入 `05_Management/04_Quality_Standards/github_weekly/`，只供参考，不自动改角色。

## 3. 总体架构

```mermaid
flowchart TD
    P["Phil：问题与产品目标"] --> W["桌面工作台 AI_Workflow.cmd"]
    W --> C00["C00 总制片（本机引擎 pipeline.py）"]
    C00 --> I["C01 立项书 → (B01 定位) → 本线负责人方向方案"]
    I --> H1{"H1 Phil 确认方向"}
    H1 -->|退回| I
    H1 -->|批准| L["本线流水线：制作 ↔ 审查 自动返工"]
    L --> A["C02 成品验收审计"]
    A --> B["B02 文案 → B06 网站与开源包 → B03 渠道 → B05 指标 → B04 发布准备包"]
    B --> C03["C03 候选清单（SHA-256）"]
    C03 --> H2{"H2 Phil 验收成品"}
    H2 -->|退回并指定步骤| L
    H2 -->|通过| Z["归档 11_Products/运行编号"]
    Z -->|勾选的渠道| N["n8n 发布执行"]
    N --> S["YouTube 直传 · Socialync：X · Facebook · Instagram · TikTok"]
    N --> G["GitHub 代码库 · Release · OzAtlas 网站"]
    S & G --> M["n8n 每日同步真实数据 → 第 1/7/30/90 天 B05 复盘"]
    C00 -.每步同步.-> PC["Paperclip：组织、工单、用量"]
```

| 层 | 组件 | 职责 |
|---|---|---|
| 决策 | Phil | 方向（H1）与成品验收（H2） |
| 界面 | [桌面工作台](00_Platform/07_System_Configuration/Desktop/) + [studio.py](00_Platform/06_Python_Workers/studio.py) | 输入目标、查看进度、审批、调整角色 |
| 编排 | [pipeline.py](00_Platform/06_Python_Workers/pipeline.py)（C00 总制片） | 按登记表顺序调度、自动检查、返工循环、额度切换、暂停续跑、归档 |
| 登记 | [agents.json](00_Platform/07_System_Configuration/agents.json) | **唯一配置来源**：角色、流水线步骤、产物路径、审查关系、规则、限制 |
| 智能体 | [agent_cli.py](00_Platform/06_Python_Workers/agent_cli.py) → Claude Code / Codex CLI | 以订阅登录在项目目录内作为“会动手的智能体”运行：读写文件、执行代码、联网检索（按角色） |
| 检查 | [checks.py](00_Platform/06_Python_Workers/checks.py) | 产物存在性与格式校验、SHA-256 |
| 工具 | 本机 Python/Conda、.NET SDK、FFmpeg、Manim、LibreOffice、Windows SAPI | 真实计算、编译、渲染、合成 |
| 管理平台 | Paperclip、n8n、本机接口 [bridge.py](00_Platform/06_Python_Workers/bridge.py) | 组织与工单看板、发布与定时自动化 |
| 数据下载 | [downloader.py](00_Platform/06_Python_Workers/downloader.py)、[clip.py](00_Platform/06_Python_Workers/clip.py) | 按清单登录、下载、断点续传、按范围读取大文件，记录 SHA-256 |
| 发布 | [publisher.py](00_Platform/06_Python_Workers/publisher.py)、[keys.py](00_Platform/06_Python_Workers/keys.py) | 只发布 H2 冻结的内容；密钥在 Windows 凭据管理器 |
| 科研论文 | [06_AI_Paper](06_AI_Paper/README.md) | 独立的并行流程、7 个角色和窗口程序；共用上面的智能体、检查、下载、发布和同步程序 |
| 软件 | [07_AI_App](07_AI_App/README.md) | 独立的并行流程、6 个角色、本机编译和测试程序、窗口程序；调度在共用的 [flow.py](00_Platform/06_Python_Workers/flow.py) |
| 课程 | [08_AI_Course](08_AI_Course/README.md) | 独立的并行流程、6 个角色、本机英文配音、真人画面（ComfyUI）、教学画面和检查程序、窗口程序；调度同样在 flow.py |
| 自动同步 | [gitsync.py](00_Platform/06_Python_Workers/gitsync.py) | 每天一次的三个独立更新：`run paper` 只处理科研，`run app` 只处理软件和 Tools，`run course` 只处理课程代码库（第 8.1 节） |
| 存储 | 项目目录 00–12 类型编号；`05_Management/02_Task_Registry` | 产物、报告、运行记录 |

与 v3 的根本区别：v3 的模型只能输出受限 JSON，由几个固定小程序生成产物，所以只能做 4 种统计、单页网页和幻灯片视频。v4 让 Claude Code 与 Codex 作为**真正的工作智能体**（像 MetaGPT/AI-Scientist 那样写代码并运行），因此可以写论文、建 .NET 解决方案、写 Manim 场景并渲染。

## 4. 角色体系

执行方：**Claude** = Claude Code，**Codex** = Codex CLI，**跨平台** = 随制作方而定：Codex 的产物和 Claude Code 专属模块由 Claude Code 审查，其余由 Codex 审查，**本机** = 引擎直接执行。每个角色的完整说明（使命、职责、禁止、在流水线中的位置）由 `configure.py` 生成：共享角色在 [05_Management/01_Agent_Registry/roles](05_Management/01_Agent_Registry/roles/)，各线角色在各部门 `00_Management/01_Agent_Roles/`。

### 4.1 共享核心（软件和课程共用）

| ID | 角色 | 执行方 | 职责 | 参考 |
|---|---|---|---|---|
| C00 | 总制片 | 本机 | 选流水线与项目、按 SOP 调度、返工循环、额度切换、暂停续跑、汇总待你决定的事 | MetaGPT、ViMax Producer |
| C01 | 需求分析师 | Claude（联网） | 把一句话扩写成立项书：成品定义、范围、非目标、验收标准 AC、假设、需拍板的选项 | BMAD Analyst、spec-kit |
| C02 | 验收官 | 跨平台 | H2 前逐条核对 AC，实际打开/运行/播放成品，给你一页验收摘要 | agency-agents Reality Checker |
| C03 | 交付管理员 | 本机 | 候选清单与 SHA-256；H2 通过后归档 | release-please |
| C04 | 交叉校正官 | 跨平台 | 原平台与交叉修改都失败后，诊断根因、选定重做起点并写修改指令 | ChatDev、superpowers |

### 4.2 共享经营与发布

| ID | 角色 | 执行方 | 职责 | 在流程中的位置 |
|---|---|---|---|---|
| B01 | 产品定位与品牌 | Claude（联网） | 用户画像、同类对比、差异化、命名、一句话定位 | 软件、课程线 H1 之前 |
| B02 | 内容营销 | Claude | 各渠道标题与文案，`posts.json` 可直接投递 | 验收审计之后 |
| B06 | 网站与开源发布编辑 | Claude（联网） | OzAtlas 中英文新页面、GitHub 代码库 README 与公开文件清单 | 文案之后 |
| B03 | 渠道与增长 | Claude（联网） | 首发渠道、节奏、零预算增长实验 | 同上 |
| B05 | 数据分析 | Codex | 指标、口径、第 1/7/30/90 天复盘模板 | 同上 |
| B04 | 发布经理 | Claude | 发布准备包、逐渠道检查单、回滚方案 | 同上 |

### 4.3 科研论文（AI Paper）

R1 研究负责人、R2 文献研究员、R3 数据工程师、R4 实验分析师、R5 论文作者、R6 独立审查员、R7 发布编辑。职责见 [AI Paper 说明](06_AI_Paper/README.md)。原来的 R01–R10 和科研用到的共享角色已合并进这 7 个角色；DOI 和数字核对、代码复现、文件清单改由程序完成。

### 4.4 Windows 软件线（旧流程，已由 AI App 代替）

新软件由 AI App 的 S1 产品负责人、S2 设计师、S3 开发工程师、S4 测试工程师、S5 审查员、S6 发布编辑完成，见 [AI App 说明](07_AI_App/README.md)。下表只用于读取旧记录。

| ID | 角色 | 执行方 | 职责 |
|---|---|---|---|
| S01 | 产品经理 | Claude（联网） | PRD：用户故事、优先级、验收标准（H1 前） |
| S02 | 系统架构师 | Claude（联网） | 技术选型（默认 .NET 8 WPF + MVVM）、模块、数据、依赖、安全 |
| S03 | UI/UX 设计师 | Claude | 窗口结构、SVG 线框图、交互状态、视觉规范 |
| S04 | 项目经理 | Claude | 拆成有序开发任务，每个任务对应 AC 与测试 |
| S05 | 开发工程师 | Codex | 完整解决方案与单元测试，`dotnet build/test` 通过 |
| S06 | 测试工程师 | Claude 写用例；测试执行跨平台 | 开发前独立写验收用例；开发后实际构建运行并出测试报告 |
| S07 | 代码审查员 | 跨平台 | 正确性、架构一致性、安全、性能、可维护性 |
| S08 | 构建发布工程师 | Codex | `dotnet publish`、便携 zip、SHA256SUMS、版本与发布说明、解压冒烟 |
| S09 | 技术文档工程师 | Claude | 用户手册、README、CHANGELOG |

### 4.5 课程视频线（旧流程，已由 AI Course 代替；参考 ViMax、Toonflow、Code2Video、TheoremExplainAgent、MoneyPrinterTurbo）

| ID | 角色 | 执行方 | 职责 |
|---|---|---|---|
| E01 | 课程总监 | Claude（联网） | 系列大纲：模块、分集、每集可观察学习目标、时长、测评（H1 前） |
| E02 | 知识研究员 | Claude（联网） | 每集知识库、权威来源、例子、常见误区 |
| E03 | 编剧 | Claude | 短剧式叙事（钩子→冲突→揭示→迁移）逐镜旁白；练习与答案分开存放 |
| E04 | 分镜导演 | Claude | 镜头表 JSON：时长、画面类型、屏幕文字、转场 |
| E05 | 美术设定 | Codex | 视觉规范、共用 `theme.py`、封面与标题卡样张，保证跨集一致 |
| E06 | 动画演示工程师 | Codex | 每镜 Manim/Matplotlib/代码演示场景并渲染 1080p 片段 |
| E07 | 画面质检 | 跨平台 | 抽帧检查重叠、溢出、配色、与分镜不一致 |
| E08 | 配音师 | Codex | Windows SAPI 逐镜旁白、读音表、时长清单 |
| E09 | 剪辑师 | Codex | FFmpeg 合成每集成片、SRT 字幕、章节、课程资料包 |
| E11 | 短视频编辑 | Codex | 每集剪成 9:16 竖屏短视频，供 X、Facebook、Instagram、TikTok |
| E10 | 试学评审 | 跨平台 | 扮演学员盲做练习，再对照答案评估教学效果与事实 |

## 5. 流水线

每条线的顺序、输入、产物路径都在 `agents.json → lines`，编译后的副本在各部门 `00_Management/02_Workflows/workflow.json`。`{run}` 表示运行编号，所有产物按 00–12 类型目录存放在 `<类型目录>/{run}/` 下，不同运行互不覆盖。

### 5.1 科研论文

由 AI Paper 完成：方案 → H1 → 数据、文献、方法同时准备 → 实验与初稿同时进行 → 审查和自动复现 → 论文 → 审查和自动核对 → 投稿材料与网页 → H2。流程图和规则见 [AI Paper 说明](06_AI_Paper/README.md)。

### 5.2 Windows 软件（旧流程，已由 AI App 代替）

AI App 的流程：环境检查 → 方案 → 设计 → H1 → 开发与用例同时进行 → 本机编译和启动 → 测试、审查、长测同时进行 → 手册和网页 → H2。下图只用于读取旧记录。

```mermaid
flowchart LR
    a[C01 立项书] --> b[B01 定位] --> c[S01 PRD] --> H1{H1}
    H1 --> d[S02 架构] --> e[S03 UI/UX] --> f[S06 验收用例] --> g[S04 任务拆解] --> h[S05 编码]
    h --> i{{S06 测试执行}} --> j{{S07 代码审查}}
    i -->|返工| h
    j -->|返工| h
    j --> k[S08 构建打包] --> l[S09 文档] --> m{{C02 验收}} --> n[发布准备] --> o[C03 清单] --> H2{H2}
```

| # | 步骤 | 角色 | 主要产物 |
|---|---|---|---|
| 1–3 | 立项书、产品定位、PRD | C01、B01、S01 | `00_Requirements/{run}/brief.*`、`positioning.md`、`prd.md` |
| 4 | **H1** | Phil | — |
| 5 | 架构设计 | S02 | `00_Requirements/{run}/architecture.md` |
| 6 | UI/UX 设计 | S03 | `ui_spec.md`、`05_Images/{run}/wireframes/*.svg` |
| 7 | 验收用例设计（开发前） | S06 | `10_Quality_Control/{run}/test_plan.md`、`acceptance_tests.json` |
| 8 | 开发任务拆解 | S04 | `00_Requirements/{run}/tasks.md` |
| 9 | 编码实现 | S05 | `04_Code/{run}/`（含 `.csproj`）、`08_Results/{run}/build/build_log.md` |
| 10 | 测试执行（审查） | S06 | `test_report.md`，可退回 9，最多 3 轮 |
| 11 | 代码审查（审查） | S07 | `code_review.md`，可退回 9、5，最多 2 轮 |
| 12 | 构建与打包 | S08 | `08_Results/{run}/release/*.zip`、`SHA256SUMS.txt`、`release_notes.md` |
| 13 | 用户文档 | S09 | `09_Documents/{run}/user_manual.md`、`README.md` |
| 14–20 | 验收审计、发布准备、候选清单 | 共享角色 | 见 5.4 |
| 21 | **H2** | Phil | — |

### 5.3 课程视频（旧流程）

```mermaid
flowchart LR
    a[C01 立项书] --> b[B01 定位] --> c[E01 系列大纲] --> H1{H1}
    H1 --> d[E02 知识研究] --> e[E03 剧本] --> f[E04 分镜] --> g[E05 美术设定] --> h[E06 动画片段]
    h --> i{{E07 画面质检}} --> j[E08 配音] --> k[E09 剪辑合成] --> k2[E11 竖屏短视频]
    i -->|返工| h
    k2 --> l{{E10 试学评审}} --> m{{C02 验收}} --> n[发布准备] --> o[C03 清单] --> H2{H2}
    l -->|返工| e
```

| # | 步骤 | 角色 | 主要产物 |
|---|---|---|---|
| 1–3 | 立项书、产品定位、系列大纲 | C01、B01、E01 | `brief.*`、`positioning.md`、`00_Requirements/{run}/syllabus.md`、`syllabus.json` |
| 4 | **H1** | Phil | — |
| 5 | 知识研究 | E02 | `09_Documents/{run}/research/knowledge_base.md`、`sources.md` |
| 6 | 分集剧本 | E03 | `09_Documents/{run}/scripts/ep*.md`、`exercises/questions.md`、`answers.md` |
| 7 | 分镜 | E04 | `09_Documents/{run}/storyboards/ep*.json` |
| 8 | 美术设定 | E05 | `05_Images/{run}/style/style_guide.md` 与样张、`04_Code/{run}/style/theme.py` |
| 9 | 动画与演示片段 | E06 | `04_Code/{run}/scenes/*.py`、`07_Videos/{run}/clips/*.mp4` |
| 10 | 画面质检（审查） | E07 | `visual_qc.md`，可退回 8、9，最多 2 轮 |
| 11 | 配音 | E08 | `06_Audio/{run}/narration/*.wav`、`lexicon.md` |
| 12 | 剪辑合成与课程包 | E09 | `07_Videos/{run}/episodes/*.mp4`、`subtitles/*.srt`、`09_Documents/{run}/course/` |
| 13 | 竖屏短视频 | E11 | `07_Videos/{run}/shorts/*.mp4`、`shorts.json` |
| 14 | 试学评审（审查） | E10 | `learner_review.md`，可退回 6、9、11、12、13，最多 2 轮 |
| 15–21 | 验收审计、发布准备、候选清单 | 共享角色 | 见 5.4 |
| 22 | **H2** | Phil | — |

### 5.4 软件和课程共用的收尾

| 步骤 | 角色 | 产物 |
|---|---|---|
| 成品验收审计（审查，可退回本线任一制作步骤 1 次） | C02 | `10_Quality_Control/{run}/acceptance.md` |
| 发布文案 | B02 | `09_Documents/{run}/launch/copy.md`、`posts.json` |
| 网站页面与开源发布包 | B06 | `09_Documents/{run}/publish/site/`、`repo/README.md`、`manifest.json` |
| 渠道与增长计划 | B03 | `launch/channel_plan.md` |
| 指标与复盘方案 | B05 | `launch/metrics_plan.md`、`review_template.csv` |
| 发布准备包 | B04 | `launch/launch_checklist.md` |
| 候选成品清单 | C03 | `08_Results/{run}/candidate/manifest.json` |

各线默认渠道：科研 = GitHub 科研代码库 + OzAtlas 网站；软件 = GitHub 软件代码库 + GitHub Release 安装包 + OzAtlas 网站；课程 = YouTube 直传 + Socialync 四个平台 + OzAtlas 网站 + GitHub 课程代码库。

## 6. 运行机制

**状态**：`QUEUED → RUNNING → WAITING_H1 → (QUEUED → RUNNING) → WAITING_H2 → ACCEPTED`；旁支 `PAUSED`（暂停/额度/登录/缺少数据账号/引擎异常，可继续）、`BLOCKED`（重试或返工轮数用尽，需要你决定）、`CANCELLED`。

**每一步的任务合同**（引擎自动拼装，完整提示保存在 `<项目>/12_Logs/{run}/agents/`）：角色卡（使命、职责、禁止、参考仓库）→ 全局规则 → 你的问题与本线成品定义 → 你在 H1/H2 写过的全部要求 → 已批准的立项书 → 本步任务 → 上游产物路径（只读）→ 必须产出（路径、格式、最低要求）→ 返工意见 → 你对该角色的长期要求 → 本机工具清单 → 报告格式。

**智能体必须写报告**：制作步骤写 `10_Quality_Control/{run}/steps/<步骤>.json`（status、summary、outputs、commands、open_issues）；审查步骤写 `verdicts/<步骤>.json`（verdict pass/revise、score、issues[severity, step, detail]、rework、checked）。格式见 [run_schema.md](05_Management/02_Task_Registry/run_schema.md)。

**自动检查**（C00）：报告存在且有效、每个声明产物存在且格式正确（文件头、JSON 字段、BibTeX 条数、字数、目录文件数、MP4 可解码时长）。超过字数上限也算不通过；你退回的步骤若产物与上一版完全相同，同样不通过。不通过 → 进入交叉校正（6.1）。

**审查与返工**：revise 时退回问题所指的最早步骤，被点名的步骤按 6.1 的分工修改，该步到审查步之间全部重做（旧版本摘要保留在时间线上），审查轮数到上限后：只剩 minor/major 问题 → 记入遗留问题继续；仍有 blocker → C04 诊断；诊断后仍解决不了 → `BLOCKED`，等你写意见；也可以不写意见重新执行该步，或带遗留问题继续。

**平台选择**：角色有首选平台；普通步骤遇到额度用尽且允许切换时自动换另一平台继续（5 小时内优先避开刚用尽的平台）。审查平台按 6.1 的分工确定，不做切换，不可用就暂停。登录失效、超时、服务错误 → 暂停，恢复后从该步继续。

**并发与资源**：每条线同时 1 个运行、全部最多 3 个；标 GPU 的步骤与 AI Paper 的实验、复现共用 1 个 GPU 槽（`05_Management/03_Resource_Scheduling/gpu.lock`）。排队的运行在有空位时自动启动。

**H1 / H2**：H1 展示立项书、定位（软件/课程）与本线方向方案；退回时可选从立项书或方向方案重写。拿不准时先在 H1 的讨论区提问（见 6.3）。你在 H1/H2 写的意见（批准和退回都算）保存在运行记录的 `decisions` 中，写入后面每一步的任务合同，与立项书冲突时以意见为准。H2 展示验收摘要、发布准备包、遗留问题和候选清单；退回时选择从哪一步返工（H1 之后的步骤优先列出）。批准 H2 时复核候选清单中每个文件的 SHA-256，被改动过就拒绝归档，然后复制到 `11_Products/{run}/` 并写 `ACCEPTED.json`，再发布勾选的渠道。大型预处理数据留在原处，只在清单中引用。

### 6.1 交叉校正

每个角色的交叉验证方式由你在「角色团队」选择。没有改动时使用下面的默认分工。

| 选项 | 含义 |
|---|---|
| 不交叉验证，只用所选平台 | 撰写和修改都不换平台；自动检查两次不通过就停下来等你 |
| 出错时由另一平台修改 | 完成后不额外复核；未通过检查、被审查要求返工或被你退回时，由另一平台修改 |
| 完成后由另一平台复核 | 每次完成后都由另一平台审查或复核，有问题也由它修改 |

- 默认值：下面第一部分的角色为“不交叉验证”，其余 Claude Code 角色为“出错时修改”。只要实际由 Codex 完成，默认就是“由 Claude Code 复核”。你明确选择后，以你的选择为准。
- 审查角色的模型默认随制作方决定，也可以固定为某个模型，固定后审查范围内的全部产物都由它审查。固定的平台若不能满足某个产物的“复核”要求，引擎会为该产物单独加一次复核。

**一、默认只用 Claude Code、不交叉验证的模块**

| 流水线 | 角色 | 步骤 |
|---|---|---|
| Windows 软件 | C01、B01、S01 | 立项书、产品定位、产品需求文档 |
| 课程视频 | C01、B01、E01、E02、E03 | 立项书、产品定位、系列大纲、知识研究、分集剧本 |

这些角色在 `agents.json` 中标有 `cross: off`。撰写、未通过检查后的修改、你退回后的重写都由 Claude Code 完成，不换 Codex；自动检查两次不通过就停下来等你。验收审计（C02）仍然保留，但由 Claude Code 在新会话中以独立审查角色执行。Claude 额度用尽时暂停等待。

**二、Codex 完成的产物默认都由 Claude Code 复核**

- 有审查步骤的：只要被审查产物中有一项由 Codex 完成，该审查就由 Claude Code 执行。
- 没有审查步骤的（如 B05 指标方案，或因额度切换、交叉修改而由 Codex 完成的步骤）：完成后立即由 Claude Code 复核一次，有 blocker 或 major 问题就由 Claude Code 修改。复核前若 Claude 额度用尽，流程暂停，恢复后只补复核，不重做。
- 被审查的产物都由 Claude Code 完成且不属于专属模块时，才由 Codex 审查；专属模块此时只作参考，不在 Codex 的审查范围内。

**三、其他步骤出错时交叉修改**，见下表。

| 出错情况 | 处理 |
|---|---|
| 产物缺失、格式不对、角色报告做不到 | 立即交给另一平台，读上一版与错误原因，在原位修改 |
| 审查要求返工 | 被点名的步骤由另一平台修改；改完后按上面的分工重新审查 |
| 你在 H1/H2 退回 | 返工起点由另一平台修改，后续步骤重新执行 |
| 两个平台都失败，或返工后仍有阻断问题 | C04 由与最后一次尝试不同的平台诊断全流程（专属模块的审查由 Claude Code 诊断），指定从哪一步重做，自动执行一次 |
| 诊断后仍失败，或诊断认为需要你决定 | 停下来，把根因和问题写给你。你写下意见后，C04 先读意见，再决定从哪一步继续；意见也写入后面每一步 |
| 你在「角色团队」更换模型 | 正在执行的步骤停下，由新选择接着做，已写好的文件保留；等旧平台额度的任务改用新选择并继续；你的选择优先于流程原定的交叉修改平台 |
| 审查报告本身无效 | 同一平台重审一次 |
| 另一平台额度用尽或停用 | 暂停等待，不会退回原平台修改 |

### 6.2 额度规划

订阅没有公开的精确额度，所以按**调用次数**规划，每次调用的 token、耗时与角色都记入 `05_Management/03_Resource_Scheduling/usage.jsonl`，并同步到 Paperclip。每一步的计划见工作台「额度规划」。

| 流水线 | 一次通过 | 预计时间 | 单次运行上限 |
|---|---|---|---|
| 科研论文（AI Paper） | 14 次，数据每多一组加 1 次 | 取决于数据量；互不依赖的步骤同时进行 | 100 次 |
| 软件（AI App） | 7 次 | 约 2–3 小时，不含长时间测试 | 80 次 |
| 课程（AI Course） | 4 + 6 × 集数，3 集为 22 次 | 主要是生成真人画面的时间，见 AI Course 说明 | 180 次 |

每个平台默认 5 小时内最多 40 次、24 小时内最多 150 次。达到上限时，普通步骤换平台；Claude Code 专属模块、交叉修改、审查和复核暂停等待。这些是起始估计，请按实际额度在 `agents.json → budget` 调整。

**额度用完后自动继续。** Claude Code 或 Codex 提示额度用尽、又不能换平台时，引擎读取提示中的恢复时间（5 小时或每周额度都适用），后台进程等到恢复后 2 分钟自动继续。没有给出时间时每 30 分钟重试一次。达到本机规划上限时，按最早可再次调用的时间计算。等待期间可以关闭工作台；电脑重启后，打开工作台就会接着等待或继续。你手动暂停，或因登录失效、模型不可用、单次运行上限等原因停下的，不会自动继续。

### 6.3 H1 讨论区

- 只在 `WAITING_H1` 时可用，一次回答一个问题，由本线负责人角色（S01 / E01）回答；AI Paper 中任何时候都可以讨论，由 R1 回答；默认 Claude Code，也可以选 Codex；所选平台额度用尽时会提示，不自动更换。
- 智能体以只读方式启动：Claude Code 只开放读取、检索和网页工具；Codex 使用 `--sandbox read-only`。可读本部门目录，便于对照其他项目的资料。
- 需要改方案时，回答末尾附“修改意见清单”，累计列出到目前为止的全部修改。你点「放入我的意见」并退回后才会修改方案；讨论原文不会传给制作步骤。
- 每次提问计 1 次调用，记入额度规划与本次运行的上限；对话保存在运行记录的 `discussion` 中。

### 6.4 模型选择

每次启动、继续流程或在讨论区提问时，引擎重新检索一次，再用检索到的模型运行；结果写入运行记录的 `models` 和 `05_Management/03_Resource_Scheduling/models.json`。同一次运行中若 CLI 更新，或距上次检索超过 6 小时，下一步会再检索。

| 平台 | CLI | 最强模型怎么确定 | 2026-12-22 实测 |
|---|---|---|---|
| Claude Code | 桌面应用自带的 CLI 与独立安装版中版本最新的一个 | 别名 `opus`，始终指向最新的 Opus；CLI 低于 2.1.354 时直接指定 `claude-opus-5-6` | claude-opus-5-6 |
| Codex | 同上 | 读取官方模型目录，取优先级最高且未标为快速、低价、旧版的模型 | gpt-6.3-astra |

- 新模型随 Claude 和 Codex 桌面应用更新，两个应用需保持自动更新。
- 推理强度默认 `xhigh`，可在「模型与环境」改为 high 或 max。
- 不使用 Claude 的 `fable`：它可能按 usage credits 另外计费，与“不使用付费 API”的规则冲突。
- 每个角色默认使用所在平台最强的模型，也可以在「角色团队」指定其他模型：Claude 可选 Sonnet、Haiku（自动跟随最新版本），Codex 的选项来自官方模型目录。因出错或额度切换而换平台时，使用另一平台最强的模型。
- 所选模型不可用时暂停并说明原因，不会自动改用较弱的模型。每一步实际使用的模型显示在流水线中。

### 6.5 参考资料

在首页或运行详情添加文件后，引擎把副本放进 `00_Requirements/{run}/references/`，并写入后面每一步的任务说明：先读相关部分，与资料不一致时必须说明理由。智能体只能读本项目目录，其他位置的资料必须这样添加。每次运行最多 20 份，单份不超过 100 MB；20 MB 以下的文件会检查是否含密钥。

### 6.6 数据账号与下载

科研在方案批准后先写下载清单，再由本机程序下载；一组数据下载完就可以开始处理。

1. **清单**：R3 查目录并写 `downloads.json`：每个文件的链接、保存位置、使用的账号和可选范围。引擎检查链接、路径和账号。
2. **先查账号**：绑定时检查密钥格式，不对就不保存。开始下载前列出缺少、过期或格式不对的账号、注册页和用途，显示在首页「等你处理」，不受影响的步骤继续。你绑定后自动继续；也可以选择不用这部分数据，后面的步骤会缩小范围并在论文中说明。
3. **下载**：在后台进行，同时 4 个文件。中断后从断点继续；网站暂时不可用时每 30 分钟重试，连续 8 次没有进展才停下。下载中密钥失效时，首页立即提醒，其余数据继续下载；重新绑定后该账号的文件自动接着下载。全国范围的 GeoTIFF 可以只读取研究区，像元值保持不变。
4. **记录**：每个文件的来源、大小、SHA-256 写入 `download_log.json`，随成品归档；原始数据留在 `01_Raw_Data`。

**安全规则**：密钥只保存在 Windows 凭据管理器，只通过 HTTPS 发送给该账号的网站，跳转到其他网站时不携带；不写进清单、日志、运行记录或提示。只接受公开网址，不下载程序和脚本，不覆盖已有文件。硬盘剩余少于 200 GB 或单次超过 1000 GB 时停止，上限在 `agents.json → downloads`。

内置 NASA Earthdata、TERN、OpenTopography。其他用固定密钥下载的网站可以在「数据账号」页面自行添加，无需改程序。

## 7. Paperclip 与 n8n

| | 负责 | 不负责 |
|---|---|---|
| **本机引擎** | 调度、模型调用、检查、交叉校正、归档 | — |
| **Paperclip** | 软件和课程角色的组织图（AI Paper 不使用）；每次运行一张总工单、每步一张子工单；按角色记录用量 | 不唤醒角色、不调用模型；在看板改状态不影响流水线 |
| **n8n** | 4 个流程：流水线事件、发布执行、每日发布效果、每周 GitHub 参考 | 不持有发布密钥，不能审批，不能指定内容 |

n8n 通过只监听 `127.0.0.1:8790`、带口令的本机接口调用三个固定动作（publish、metrics、weekly），只能传运行编号。两个平台离线时流水线照常运行，恢复后下一步自动补齐看板。费用在 Paperclip 中记为订阅内 0 元，只统计 token。

## 8. 发布

| 线 | 渠道 | 发布内容 |
|---|---|---|
| 科研 | GitHub 科研代码库 | 一次提交新增 `<slug>/`：代码、图表、论文与 README |
| 科研 | OzAtlas 网站 | 新页面 `research/<slug>/` |
| 软件 | `lofophil/software` | 新目录 `<slug>/`：源代码、中英文说明、更新记录、MIT 许可 |
| 软件 | GitHub Release | `lofophil/software` 中的 `<slug>-v<版本>`：安装包、便携版、SHA256SUMS |
| 软件 | OzAtlas 网站 | 新页面 `tools/<slug>/`，下载按钮指向 Release |
| 课程 | YouTube（官方接口直传） | 每集完整成片，先私享，到设定时间自动公开 |
| 课程 | X、Facebook、Instagram、TikTok（Socialync） | 每集竖屏短视频，各平台独立文案 |
| 课程 | OzAtlas 网站 | 新页面 `courses/<slug>/`，在视频上传成功后发布并填入视频链接 |
| 课程 | GitHub `lofophil/course` | 一次提交新增 `courses/<slug>/`：讲义、练习、字幕、剧本、分镜和教学画面代码 |

网站页面都有两份：英文页在上面的路径，中文页在 `zh/` 下的同名路径。页面链接、标题和简介由程序检查，有问题直接退给 B06 修改，不进入 H2。

1. 批准时冻结每个渠道的文案、账号、时间和文件 SHA-256；发布前再与归档版本核对，不一致就停。
2. 代码库和网站只新增目录，遇到同名路径就停，不覆盖；只有经 H2 批准的修订版可以替换自己的旧版（第 8.2 节）。公开前扫描密钥，单文件 20 MB、合计 80 MB 以内。
3. 网络中断、结果不明时标为“结果未知”，由你到平台核对后再决定，不自动重发。
4. n8n 每天核对是否真正上线并读取真实数据；缺失的数据不推算。

### 8.1 每日自动更新

科研记录和说明文档的更新不需要等 H2；软件只有在 H2 批准后才随它发布。Phil 于 2026-12-22 确定了范围；**代码库和网站都是公开的**。

Phil 于 2026-12-23 把它分成两个互不处理对方内容的更新，各有开关、状态和「立即更新」按钮：

- **AI Paper**：科研代码库 `lofophil/research` 和网站 Research 栏目。不含软件线的角色、程序和项目。
- **AI App**：软件代码库 `lofophil/software` 和网站 Tools 栏目，包括列在同一页的课程。不含科研内容。
- **AI Course**：课程代码库 `lofophil/course` 的 `workflow/`（程序、配置、说明）和首页课程列表。不含模型、运行记录和第三方文件。

下表中的“代码库”都是科研代码库。

| 位置 | 内容 |
|---|---|
| 代码库 `AI_Workflow/` | 平台程序、科研的角色配置、说明文档；不含软件线、AI App 和 AI Course |
| 代码库 `projects/<项目>/README.md` | 项目说明：由研究方案整理，不改写原文；早期任务由立项书和研究方向书合并 |
| 代码库 `projects/<项目>/code/` | 项目代码，单文件小于 1 MB |
| 代码库 `projects/<项目>/figures/` | 1–4 张典型区域图表，由 R4 命名为 `region_*.png` |
| 代码库 `projects/<项目>/records/` | 运行记录和 H1/H2 审核意见 |
| 网站 `zh/research/`（中文）、`research/`（英文） | 项目列表，以及每个项目的说明、图表和进度，链接到代码库；论文通过 H2 并发布后，列在「已发布成果」，项目页也加上链接。两个「研究」页都有入口 |
| 网站「工具」页（中英文） | 已发布的软件，通过数据文件 `assets/js/aiwf.js` 加入现有列表；有课程发布后，同页出现「课程」栏目，并生成 `courses/` 和 `zh/courses/` 列表页 |

- **不上传**：原始数据、处理后数据、论文文稿、讨论区对话、日志、其他两条线的项目，以及已终止的运行。
- **时机**：每天 9:00 一次（`agents.json → publishing.sync.hour`），由 n8n 或 Windows 计划任务启动；电脑当时没开，就在之后打开窗口或任务有进展时补上。AI Paper 窗口只启动科研更新，AI App 窗口只启动软件更新。每次每个仓库通常只有一个提交。不需要确认；急用时点「立即同步」。失败后 30 分钟重试，不影响流水线。
- **英文版**：每日更新时，项目说明有改动才由 B06（默认 Claude Code）只读翻译一次，中英文一起上线。程序核对章节、表格、链接和数字，不一致就重译，最多 3 次，不合格的译文不上线。额度用完时中文先上线，英文保留上一版并注明，后台等额度恢复后自动补译。
- **软件发布**：你在 H2 批准的源代码、安装包和网页，在每天 9:00 由 AI App 的更新发布，先发布软件，再更新工具列表。论文和课程仍在批准后立即执行。
- **软件和课程**：制作过程不公开，只有你在 H2 勾选网站后才进入列表。
- **安全**：上传前检查全部文件，发现疑似密钥就整体停止。只提交有变化的文件，不改写历史。你在 GitHub 上改过或删除的文件不会被覆盖或恢复。科研更新只写网站的研究项目页；软件更新只写已批准的软件页面、课程列表页和 `assets/js/aiwf.js`。其他页面不改。

### 8.2 修订已发布的成品

已验收的运行可以在详情页点「修订」：写明要更正的内容，选择 H1 之后的一步作为起点，该步及之后的步骤重做，再到 H2 验收。

- **验收前**：现有版本一直在线，列表不变。放弃修订时，恢复为已验收的文件和发布状态。
- **验收后**：归档到 `11_Products/{run}_v2/`（再次修订为 `_v3`），旧归档不动。勾选网站或代码库才替换旧页面，网址不变；旧版本保留在 GitHub 历史中。软件发布新的 Release，旧 Release 保留。
- **保护**：只替换本运行自己发布、且没有在 GitHub 上被改过的文件；你改过就停下并提示。
- **视频**：平台不支持替换，已发布的视频需要到各平台处理。
- **额度**：每次修订另给一份单次运行的调用上限。
- **开关**：工作台「模型与环境 → 发布账号」。

## 9. 目录约定

```text
D:\AI_Workflow\
├── 00_Platform\
│   ├── 01_Paperclip  02_n8n                  管理平台安装；02_n8n\workflows 为流程定义（不含密钥）
│   ├── 04_Claude_Configuration\policy.json   Claude Code 运行方式说明
│   ├── 05_Codex_Configuration\policy.json    Codex 运行方式说明
│   ├── 06_Python_Workers\                    引擎、平台接入、发布连接器与测试
│   └── 07_System_Configuration\              agents.json · configure.py · n8n_flows.py · weekly_github.py · 01–04 脚本 · Desktop\
├── 01_Research  02_Software  03_Education\
│   ├── 00_Management\01_Agent_Roles\         本线角色卡（生成）
│   ├── 00_Management\02_Workflows\           workflow.json（生成）
│   ├── 00_Management\03_Templates\           项目子目录模板
│   └── <项目>\00_Requirements … 12_Logs\     统一 00–12 类型编号，产物在 <类型>\<运行编号>\ 下
├── 06_AI_Paper\                              科研论文工作流：config\paper.json · engine\ · app\ · runs\
├── 07_AI_App\                                软件工作流：config\app.json · engine\ · app\ · tools\ · runs\
├── 08_AI_Course\                             课程工作流：config\ · engine\ · app\ · skills\ · studio\（生成程序和模型） · runs\
├── 04_Shared\                                 获准共享的数据、模型、模板、参考资料
└── 05_Management\
    ├── 01_Agent_Registry\                     agents.yaml（生成）、roles\（共享角色卡）
    ├── 02_Task_Registry\                      runs\、sync\、projects.json、settings.json、run_schema.md
    ├── 03_Resource_Scheduling\                usage.jsonl（每次调用的用量）、gpu.lock
    ├── 04_Quality_Standards\                  质量与验收标准、github_weekly\
    ├── 05_Permission_Policies\                权限矩阵
    ├── 06_Budget_Management\
    └── 07_System_Logs\                        doctor.json、archive\（v3 完整归档）
```

## 10. 本机工具链与能力边界

| 能力 | 本机现状 | 对产出的影响 |
|---|---|---|
| 论文 PDF | 无 LaTeX/Pandoc；有 LibreOffice 与 python-docx | 论文以 Markdown 源稿 + DOCX，经 LibreOffice 转 PDF；需要 LaTeX 期刊模板时请先批准安装 TeX（如 Tectonic） |
| 科研计算 | Conda 环境（rasterio/GDAL、numpy/scipy、torch）、RTX 3090 | 可做中等规模遥感与机器学习实验；数据由本机程序在后台下载，不受步骤时限影响 |
| Windows 应用 | .NET SDK 8.0 / 9.0，本机无 NuGet 缓存 | WPF/WinForms 可构建；测试框架等 NuGet 包需联网还原，因此 S05/S06/S08 打开了沙箱网络，包缓存放在项目的 `12_Logs/_cache`；无代码签名证书与安装器工具，交付便携 zip |
| 课程教学画面 | Manim 0.21（podcast-video 环境，无 LaTeX，需用 Text 而非 MathTex）、Matplotlib | 讲解动画、图表、代码演示可自动生成；真人画面由 AI Course 自带的 ComfyUI 生成（`08_AI_Course/studio`，RTX 3090） |
| 配音字幕 | Windows SAPI（Huihui 中文、Zira 英文）、faster-whisper、FFmpeg | 合成音质为系统 TTS 水平；如需更自然的声音需另行批准 TTS 方案 |
| 联网 | 仅 `network=true` 的角色 | 文献、数据、竞品与资料检索；其他角色断网工作 |

能力不足时，智能体应在报告中写 `blocked` 说明缺什么，而不是降级造假；你可以在 H1 前通过立项书的“需拍板选项”看到这些约束。

## 11. 修改与扩展

1. 修改角色或流程只改 [agents.json](00_Platform/07_System_Configuration/agents.json)：`roles` 增减角色，`lines.<线>.steps` 增减或调整步骤，`templates` 是共用步骤。科研论文改 [paper.json](06_AI_Paper/config/paper.json)，软件改 [app.json](07_AI_App/config/app.json)，课程改 [course.json](08_AI_Course/config/course.json)。`agents.json` 中的三条线只用于读取旧记录。
2. 运行 `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform/07_System_Configuration/configure.py` 重新生成角色卡、workflow.json 与 agents.yaml（会先做一致性校验：步骤只能引用前面的步骤、必须恰好有 H1/H2、角色必须存在）。
3. 运行 `python -I -B 00_Platform/06_Python_Workers/test_pipeline.py` 确认离线测试通过。
4. 调整某个角色的模型、交叉验证方式或工作要求，不必改文件：在工作台「角色团队」中选择或填写即可。
5. 已开始的运行使用新配置继续（步骤按编号匹配）；删除或改名正在使用的步骤前，先让相关运行结束。

## 12. 已知限制

- 数据下载用本机模拟网站测试过，也用真实网站核对过公开链接和按范围读取；2026-12-22 起已用真实的 NASA 密钥下载 VIIRS 文件；TERN 和 OpenTopography 还没有用真实密钥下载过。需要提交订单再等待的服务（Copernicus CDS、USGS M2M、Google Earth Engine 等）不支持，要手动下载。
- **尚未用真实任务跑通整条流水线。** 离线测试用模拟智能体验证了调度、返工、切换、暂停、归档；真实论文/软件/课程的质量取决于订阅模型在长任务中的表现，首次运行请从小目标开始（一篇短论文、一个单窗口工具、一套 2–3 集短课）。
- 每个步骤是一次独立的 CLI 会话，长步骤（实验、编码、渲染）受单步超时限制（默认 60 分钟，重型角色 120 分钟），智能体需自行写检查点。
- 订阅额度：一条完整流水线一次通过需 14–20 次智能体调用，其中大部分由 Claude Code 完成，加上返工；同时运行会更快耗尽额度。使用最强模型和 xhigh 强度时，每次调用消耗的额度也更多。
- 隔离主要依靠 CLI 的工作目录与权限设置（Codex 有沙箱，Claude Code 在 Windows 上没有 OS 级沙箱），详见 [权限矩阵](05_Management/05_Permission_Policies/权限矩阵.md)。
- 发布连接器用模拟服务器和演练模式验证过，还没有用真实账号发布过；首次请选一个渠道、TikTok 选“仅自己”试发。
- Socialync 的统计是账号级的，不能归因到单条作品。收益与收款没有接入。
- 网站只新增页面，不会修改首页和导航；需要从首页链接过去时请自己加。

## 13. 从 v3 到 v4 的变化

| 移除或替换 | 原因 |
|---|---|
| 三套并存的角色编号（30 / 33 / 24 提案）、R07/S07/E07 逐步自检员、G01–G05、P01–P04 | 统一为一个登记表 41 个角色；逐步自检改为本机自动检查 + 专业审查，避免每步双倍请求 |
| 五种执行方式（自动制作 / 多角色接力 / 单角色 / 人工关卡 / 离线自检） | 只保留一种：全自动流水线 + H1/H2 |
| 固定小程序生成产物（4 种统计、单页网页、幻灯片视频） | 智能体在项目目录内直接写代码、运行、生成真实成品 |
| Paperclip 工单镜像与 n8n 交接核对 | 4.1 重新接入，但改了分工：两者离线不会卡住流水线 |
| v3 的 Socialync / OzAtlas 发布 | 4.1 重写：H2 一次批准，冻结内容后由 n8n 触发；新增科研代码库 |
| 收益登记 | 未接入 |
| 旧任务库 `workflow.sqlite3`、旧日志与测试产物、旧提案与周报 | 已整体归档 |

v3 的全部代码、配置、文档与日志打包在 `05_Management/07_System_Logs/archive/AI_Workflow_v3_2026-12-19.zip`（不含 exe/dll 等可重新生成的二进制文件和 Paperclip/n8n 的 npm 安装）。
