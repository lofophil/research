# 数据步骤代码

从项目根目录运行，路径都是相对路径。脚本只读 `01_Raw_Data`，数据写入 `02_Processed_Data/R-20261220-225634`。重算原始哈希的分块检查点放在本轮 `12_Logs` 下的 `scratch/data_recheck`。以下是重建次序。对已有冻结版只核验时，运行环境 B 的 `freeze.py --verify`。不要用优化模式关闭断言。

| 顺序 | 脚本 | 作用 | 环境 |
|---|---|---|---|
| 1 | `inventory.py` | 核对 58,799 个文件的大小和 SHA-256 | A |
| 2 | `unpack.py`、`boundary.py` | 解压；下载 ABS 州界 | A |
| 3 | `rasters.py`、`viirs.py`、`scenes.py`、`exceptions_dea.py` | 逐文件质检；2001–2020 年逐月平均 R；核对两套 K、LS | A |
| 4 | `spatial.py` | 流域、留出区、5 km 缓冲、土地利用分组 | A |
| 5 | `prepare.py` | 月份表；SLATS 样点整理 | A |
| 6 | `v310.py`、`viirs_month.py VJ143IA4` | 生成下一步所读的 V310 和 VIIRS 两份开发期清单 | B |
| 7 | `catalogue.py` | 汇总质检结果，写 `qc.json` 和 DEA 开发期清单 | A |
| 8 | `dea_month.py`、`release.py` | 2020 年 1、4、7、10 月分量试算 | A |
| 9 | `dea_monthly.py 2016 2017 2018 2019 2020 2021 2022 2023` | 30 m 和 500 m，按月续跑 | B |
| 10 | `viirs_month.py VJ143MA4`、`viirs_month.py mosaic`、`factors.py` | 敏感性波段、同尺度镶嵌、固定因子配准 | B |
| 11 | `fusion_qc.py` | 131 个月的编码及缺测质检，写 `fusion_valid`、`fusion_months.csv`，不含覆盖度 | B |
| 12 | `encoding.py`、`checks.py` 分别带参数 `hash`、`dea`、`agg`、`mask` | 编码和数值检查 | B |
| 13 | `recheck.py`、`source_evidence.py` | 全量重算 SHA-256 和公开元数据核对，均可用 `--resume` 续跑。网页不稳定时保留已取证的响应摘要 | B |
| 14a | `fusion_codes.py` | 统计融合产品 101–254 编码及其 3×3 邻域，按事先写定的判据定规则。只用融合产品自身 | B |
| 14b | `fusion_prepare.py --self-test 2019-09`、`fusion_prepare.py --internal` | 用 DEA 做聚合自测；按 Phil 的内部分析决定生成 96 个月的 `fusion_500m`，可续跑 | B |
| 14c | `fusion_check.py outputs`、`fusion_check.py recompute`、`fusion_prepare.py --check-hold` | 检查范围、掩膜和像元数；6 个月独立重算；确认无关文件、篡改的登记和测试月份仍被拒绝。三条可并行 | B |
| 15 | `prepare.py calendars`、`development.py`、`viirs_month.py check`、`seed_check.py` | 只重建月份表；检查拟合及选模输入；复算 VIIRS 分幅；复核解压与 SEED 网格 | B |
| 16 | `summary.py`、`freeze.py`、`freeze.py --verify` | 汇总、首次封存和核验。本轮用 `--revise` 加原清单 SHA-256，原索引保存到 `previous_manifests` | B |

`grid30.py` 是 30 m 像元归入 V310 格的公共函数。

- 环境 A：`C:\ProgramData\miniconda3\envs\sierraleone\python.exe`（Python 3.10.20，GDAL 3.10.3）。
- 环境 B 使用 `C:\ProgramData\miniconda3\python.exe -B -I -X utf8`，版本见 `summary.json`。2026-12-23 的融合产品处理用同一解释器，命令写作 `python -I`。
- `viirs_month.py` 是 B 环境的重写版。`VJ143IA4_development` 中的现有文件由旧版在 A 环境生成，新版抽查 40 个分幅月重算，数值全部相同。
- `development.csv` 是拟合和选模入口。拟合的 V310 使用 `V310_fit`，阈值和历史参考另用 `V310_development`。DEA 和融合产品的 500 m 文件都必须另按第 2 波段 ≥0.70 筛选。2024 年起只准做完整性、投影、编码和缺测检查。
- 协议第 4.3 节要在 30 m 上先算 C。融合产品没有另存 30 m 副本，直接读 `development.csv` 的 `fusion_30m_raw`。读取时必须先用 `fusion_prepare.decode()` 套用编码规则（0–100 为覆盖度，101–255 缺测），再套用 `fusion_30m_mask` 所列的掩膜。原始文件含留出流域的像元，不套掩膜会造成泄漏。
- `fusion_500m` 四个波段依次为平均覆盖度、有效面积比例、101–110 编码的像元数、格内 30 m 像元总数。截到 100 的敏感性分析：设有效像元数 v = 第 2 波段 × 第 4 波段，则均值 = (第 1 波段 × v + 100 × 第 3 波段) / (v + 第 3 波段)。
- **融合产品的许可未确认。** 当前按 Phil 2026-12-23 的决定仅限本项目内部分析，不得对外分发融合文件及其衍生栅格，投稿前必须确认许可。这项决定不是 CSIRO 的许可。对外提供代码或数据包时，须排除 `01_Raw_Data/CSIRO_TC`、`fusion_500m` 和 `fusion_valid`。
- `fusion_rights.json` 与 `data_decisions.json` 是需要保留的版本记录。生成时登记了前者的 SHA-256，改动后续跑和核验会报错。收到 CSIRO 书面答复后，据实登记许可文字、适用范围及答复 PDF 的 SHA-256，更新许可状态，再用 `fusion_prepare.py --licence 01_Raw_Data/CSIRO_requested/CSIRO_GA_reply.pdf`。届时须先移走现有 `fusion_500m`，并同步修改 `development.py`、`freeze.py` 中限定“许可未确认”的检查。
