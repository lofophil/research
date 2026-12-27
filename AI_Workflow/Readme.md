# AI Workflow 4 · 原则与操作规则

`D:\AI_Workflow` 是 Phil 的本机 AI 智能体工作室：科研论文由 **AI Paper** 完成，Windows 软件由 **AI App** 完成，课程视频由 **AI Course** 完成。AI Workflow 工作台管理共用的账号、额度和服务。Phil 只确认方向、验收成品并选择发布渠道。

- 架构与角色：[AI_Studio.md](AI_Studio.md)
- 界面操作：[工作台使用说明.md](工作台使用说明.md)
- 科研论文：[AI Paper 说明](06_AI_Paper/README.md)
- 软件：[AI App 说明](07_AI_App/README.md)
- 课程：[AI Course 说明](08_AI_Course/README.md)
- 唯一配置：科研论文为 [paper.json](06_AI_Paper/config/paper.json)，软件为 [app.json](07_AI_App/config/app.json)，课程为 [course.json](08_AI_Course/config/course.json)，共用设置和旧流程为 [agents.json](00_Platform/07_System_Configuration/agents.json)

---

## 一、核心原则

1. **人只管两头。** Phil 提出问题与产品目标，在 H1 确认方向，在 H2 验收成品并勾选发布渠道。中间的研究、开发、制作、审查、返工、发布准备全部由 AI 完成，不在中途向 Phil 提问；不确定的地方由需求分析师写成“假设 + 推荐选项”放进立项书，在 H1 一次确认。
2. **成品才算完成。** 科研交付论文 PDF/DOCX 与可复现材料，软件交付能在 Windows 上运行的 exe，课程交付能完整播放的分集视频。规划稿、代码片段或“已完成”的文字描述都不算。
3. **真实，不编造。** 数据、实验结果、文献、DOI、测试结果、运行记录必须真实存在并可追溯；做不到就报告 blocked 并说明原因。审查角色只认实际打开、运行、播放过的东西。
4. **制作与审查分离。** 制作者不能审查自己的产物；审查由独立的审查角色在新会话中完成，只写报告，不改被审查的产物。每个角色的模型和交叉验证方式由 Phil 在工作台「角色团队」选择，以下是默认分工。**Codex 完成的产物必须由 Claude Code 复核。** **C01、B01、S01、E01、E02、E03 的产物全程由 Claude Code 撰写、审查和修改，不交叉验证。** 其余步骤出错时由另一个平台修改；两次仍失败由 C04 诊断（AI Paper 中由 R6 诊断）。AI Paper 出错时也优先换平台修改；另一平台没有额度时，由原平台用新会话修改，不停下来等。方案和立项书语言精简，重点写核心问题、目标和内容。
5. **一个登记表说了算。** 角色、步骤、产物路径、审查关系只在 `agents.json`（科研论文为 `paper.json`，软件为 `app.json`，课程为 `course.json`）定义；角色卡、workflow.json、agents.yaml 都由它生成，不手改。
6. **可追溯、可恢复。** 每一步的提示、报告、产物 SHA-256、平台、耗时都有记录；任何中断都能从当前步骤继续；旧版本不覆盖。
7. **最小权限、零额外花费。** 只用已登录的 Claude Code 与 Codex 订阅，不配置付费 API，不自动充值；智能体只在本项目目录内工作；AI 角色不能发布、上传、付款或注册账号。
8. **成品发布只认 H2。** 只有你在 H2 勾选的渠道、冻结的内容会发布；新成品只新增不覆盖，修订版经 H2 批准后只替换自己的旧版；结果不明时不自动重发。唯一的例外是科研项目每日更新：平台程序、配置、文档，以及科研项目的说明、代码、典型区域图表、运行记录和审核意见，每天一次自动公开到科研代码库和网站（中文和英文）。不想公开时在 AI Paper 或工作台关闭。软件由 AI App 单独更新，只发布你批准的内容。

## 二、Phil 的操作规则

| 时刻 | 你要做的 | 不需要做的 |
|---|---|---|
| 开始 | 在工作台首页写一段话：问题是什么、想要什么成品、给谁用、有什么限制（如目标期刊、目标用户、集数与语言） | 拆任务、选模型、写提示词 |
| H1 方向确认 | 读立项书和方向方案（论文方向书 / PRD / 课程大纲），重点看“验收标准 AC”和“需拍板的选项”。拿不准先在讨论区问 AI。同意就批准；不同意写清意见退回 | 审中间稿 |
| 等待 | 可随时在工作台看进度；工作台关闭不影响后台运行 | 守着窗口 |
| 需要决定（少见） | 某个审查连续返工仍有阻断问题时，或缺少只有你能给的决定时，读问题，直接写意见并提交；也可以重新执行该步、带遗留问题继续或终止 | — |
| H2 成品验收 | 亲自打开成品（读论文、运行软件、播放视频），对照验收摘要和遗留问题。通过即归档；不通过写意见并选择从哪一步返工 | 自己修改成品 |
| 发布 | 在 H2 勾选渠道即批准公开。首次使用先在「模型与环境」绑定 Socialync、GitHub 并填写科研代码库 | 手动上传 |

**写好目标的要点**：说清成品形态和受众；有硬性要求就写出来（例如“只用公开数据”“Windows 10 也要能运行”“每集不超过 8 分钟”）；不要在目标和审核意见里放密码、密钥或个人隐私——科研线的审核意见会公开，目标会发送给订阅模型。

## 三、AI 角色必须遵守的规则

（写在每个角色每次的任务说明中，见 `agents.json → rules`）

- 不编造数据、结果、文献、DOI、引用、测试结果或运行记录；做不到就写 `blocked`。
- 只在本项目目录内读写；只写本步骤声明的产物，草稿放 `12_Logs/<运行>/scratch`；不改上游产物和他人报告。
- 不读取、索要或写入任何凭证；需要登录或体积大的数据只写进下载清单，由本机程序下载；不发布、上传、付款、群发、注册账号。
- 每个数字可追溯到代码、数据或引用；每个结论有证据位置。
- 执行过的命令与退出码写进步骤报告；长计算写检查点。
- 审查只按证据判定，不改被审查的产物；制作者不审查自己的产物。

## 四、系统运行规则

- **并发**：每条线同时 1 个运行，全部最多 3 个；AI Paper 同时 1 篇论文，AI App 同时 1 个软件，各最多 3 个 AI，互不依赖的步骤同时进行；GPU 重任务（实验、复现）同时 1 个。多出的运行自动排队。
- **重试**：每步最多 2 次尝试：首选平台一次，另一平台交叉修改一次（Claude Code 专属模块两次都由 Claude Code 执行）；审查返工轮数见 [质量与验收标准](05_Management/04_Quality_Standards/质量与验收标准.md)。
- **预算**：按调用次数规划，见工作台「额度规划」；单次运行、5 小时、24 小时都有上限。
- **平台**：Paperclip 只看，n8n 只触发，离线都不影响流水线。AI Paper 和 AI App 不使用它们，每日更新分三部分：AI Paper 只更新科研代码库和网站 Research，AI App 只更新软件代码库和网站 Tools，AI Course 只更新课程代码库。窗口没打开时，两部分都由 Windows 计划任务「AI Paper Daily」启动。
- **额度**：普通步骤额度用尽时自动切换到另一平台（可在工作台关闭）；Claude Code 专属模块、交叉修改、审查与复核不切换。额度用完时自动读取恢复时间，到点自动继续，无需手动启动。
- **数据**：需要登录的数据网站由 Phil 本人注册，在工作台「数据账号」绑定密钥。缺少账号或密钥格式不对时，任务在下载前暂停并说明怎么处理，绑定后自动继续；下载中密钥失效会立即提醒。
- **模型**：每次启动或继续流程都重新检索，并使用两个平台当前推理最强的模型；不可用就暂停，不降级。请保持 Claude 和 Codex 桌面应用自动更新。
- **暂停与继续**：暂停在当前步骤结束后生效（AI Paper 和 AI App 也可以立即暂停）；继续会从未完成的步骤开始，不重复已通过的步骤。
- **归档**：H2 通过才复制到项目的 `11_Products/<运行编号>/`（修订版为 `<运行编号>_v2`，旧版不动），复制前复核全部文件的 SHA-256。
- **记录**：运行记录在 `05_Management/02_Task_Registry/runs/`，AI Paper 在 `06_AI_Paper/runs/`，AI App 在 `07_AI_App/runs/`，AI Course 在 `08_AI_Course/runs/`；智能体提示与回复在项目 `12_Logs/<运行>/agents/`；报告在项目 `10_Quality_Control/<运行>/`。

## 五、目录规则

- 一级目录固定：`00_Platform`、`01_Research`、`02_Software`、`03_Education`、`04_Shared`、`05_Management`、`06_AI_Paper`、`07_AI_App`、`08_AI_Course`。编号不重排。科研项目和数据仍在 `01_Research`，软件项目和代码仍在 `02_Software`。
- 每个项目使用统一类型编号：`00_Requirements`、`01_Raw_Data`（入库后只读）、`02_Processed_Data`、`03_Models`、`04_Code`、`05_Images`、`06_Audio`、`07_Videos`、`08_Results`、`09_Documents`、`10_Quality_Control`、`11_Products`（只放经 H2 批准的成品）、`12_Logs`。
- 每次运行的产物放在 `<类型目录>/<运行编号>/` 下，不同运行互不覆盖。
- 你自己的原始资料（如科研任务书、已有数据）放进项目的 `00_Requirements` 或 `01_Raw_Data`，在目标里提到文件名，智能体会读取。
- 跨项目共享的资源放 `04_Shared`；不要把个人资料或凭证放进 `D:\AI_Workflow`。

## 六、维护操作

| 要做的事 | 命令（在 `D:\AI_Workflow` 下运行） |
|---|---|
| 打开工作台（共用设置和旧记录） | 双击 `AI_Workflow.cmd` |
| 打开 AI Paper（科研论文） | 双击 `AI_Paper.cmd` |
| 打开 AI App（软件） | 双击 `AI_App.cmd` |
| 打开 AI Course（课程） | 双击桌面的 AI Course 或 `AI_Course.cmd` |
| 离线测试 AI Paper | `C:\ProgramData\miniconda3\python.exe -I -B 06_AI_Paper\engine\test_paper.py` |
| 离线测试 AI App | `C:\ProgramData\miniconda3\python.exe -I -B 07_AI_App\engine\test_app.py` |
| 离线测试 AI Course | `C:\ProgramData\miniconda3\python.exe -I -B 08_AI_Course\engine\test_course.py` |
| 全面检查安装 | `powershell -ExecutionPolicy Bypass -File 00_Platform\07_System_Configuration\03_Verify_Installation.ps1` |
| 检查工具与登录 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\pipeline.py doctor` |
| 改角色或流程后重新生成 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\07_System_Configuration\configure.py` |
| 离线测试引擎 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\test_pipeline.py` |
| 命令行查看运行 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\pipeline.py status <运行编号>` |
| 重新编译桌面程序 | `powershell -ExecutionPolicy Bypass -File 00_Platform\07_System_Configuration\Desktop\build.ps1` |
| 测试数据下载（模拟网站） | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\test_downloader.py` |
| 测试服务启动和停止（模拟服务） | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\test_services.py` |
| 测试自动同步（模拟 GitHub） | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\test_gitsync.py` |
| 立即同步到 GitHub 和网站 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\gitsync.py run` |
| 测试发布连接器（模拟服务器） | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\test_publisher.py` |
| 查看额度 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\pipeline.py budget` |
| 启动 / 停止平台服务 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\06_Python_Workers\services.py start`（或 `stop`） |
| GitHub 参考项目周报 | `C:\ProgramData\miniconda3\python.exe -I -B 00_Platform\07_System_Configuration\weekly_github.py` |

Claude Code 登录失效时，在 PowerShell 运行 `claude auth login --claudeai`；Codex 登录失效时运行 `codex login`。两家账号都应保持“额外付费/自动充值”关闭。

**修改规则**：改角色、步骤或规则 → 编辑 `agents.json` → 运行 `configure.py` → 运行离线测试 → 再开始新运行。只想调整某个角色的模型、交叉验证方式或工作要求，在工作台「角色团队」修改即可，无需改文件。

**数据账号密钥**：保存在 Windows 凭据管理器的 `AIWF/Data/…` 下，规则与下面的发布密钥相同。

**密钥**：Socialync 与 GitHub 密钥只保存在 Windows 凭据管理器（`AIWF/Socialync`、`AIWF/GitHub` 网站、`AIWF/GitHub-Research` 科研），用工作台弹出的窗口填写，不要写进目标、文件或聊天。GitHub 请用细粒度令牌，网站与科研账号各一个，分别只授权 `ozatlas.github.io` 与 `lofophil` 的科研、软件代码库的 Contents 读写，因为智能体与你同用一个 Windows 账户，密钥没有系统级隔离。

**备份**：科研代码库只保存程序、说明和记录，不能代替数据备份。备份 `05_Management/02_Task_Registry`、`06_AI_Paper/runs`、`07_AI_App/runs`、`08_AI_Course/runs` 与各项目目录即可恢复全部运行。v3 旧版本完整归档在 `05_Management/07_System_Logs/archive/`。
