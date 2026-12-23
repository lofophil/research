"""Freeze code, configuration, thresholds and models, then open the test period exactly once.

    python -I s5_freeze.py freeze    writes code_freeze.json (refuses if the test period is already open)
    python -I s5_freeze.py open      writes test_opened.json (refuses if code or thresholds changed since the freeze, or if already open)
    python -I s5_freeze.py status    compares current code with the freeze
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *
CONFIG = RES / "config.json"
AMEND = RES / "amendments.json"
CFG = dict(
    primary_variant="Raw candidate cover, aggregated to 500 m before C is computed (protocol 'jia'), judged with the main formula. The 30 m C variant and the S4-corrected cover are reported beside it and do not replace it.",
    decision_area="Share of held-out unit area (test years) where cover bias, relative C bias and crossing area are all within limits. Crossing area is the mean of the 2024 and 2025 shares.",
    H1="Test years x held-out basins decide; other basins, all NSW and earlier periods are reported beside it. Cover classes by the mean of V310 and candidate decide; classes by the 2001-2015 V310 mean are a cross-check.",
    H2="Statewide mean bias = raw candidate minus V310, all NSW, 2024-01 to 2026-11. Spurious area = direct splice, all units, series 2001-01 to 2026-11.",
    H3="All NSW, mean of the 2024 and 2025 exceedance changes and hotspots of the 2024-2025 mean, 30 m C against aggregated C of the same candidate.",
    bootstrap="2000 replicates, 98.3 % intervals, seed 20261222. Agreement: basins x season-aligned 3-month blocks, replicates lacking a class are dropped and counted. Spurious area: basins x post-switch difference blocks of the same season. Erosion: basins only, because exceedance is an annual quantity.",
    held_out=["Manning", "Shoalhaven", "Gwydir", "Lachlan", "Paroo"], test="2024-01 to 2026-11", seeds=SEEDS, main_formula="Yang", extra_formulas=["Rosewell", "SEEDlike"])
A = [
    dict(id="A1", date="2026-12-23", content="第三个 C 关系（exp(-0.799 - 4.74 GC + 0.0449 GC^2 - 0.0052 GC^3)，GC 取 0-1）作为额外敏感性分析贯穿全部下游计算。", reason="2001-2015 年 SEED 年度 C 显示两个登记公式都不能复现，而该关系几乎逐像元吻合。协议 4.2.4 规定反推式不得替代基准，主公式仍为 Yang 式。", type="新增敏感性"),
    dict(id="A2", date="2026-12-23", content="C、侵蚀量和跨越面积的单元级下游阈值按土地利用类在非留出流域合并计算，留出单元套用所属地类的阈值。", reason="协议要求阈值只用非留出流域计算，留出单元因此没有自己的阈值。", type="规则具体化"),
    dict(id="A3", date="2026-12-23", content="虚假趋势的置信区间：只对切换后的差值按同季 3 个月块重抽样，参照序列的时间顺序不变，并对流域重抽样。侵蚀指标只对流域重抽样。", reason="打乱整条序列会破坏趋势本身；超标面积和热点是年度量，没有 3 个月块。", type="规则具体化"),
    dict(id="A4", date="2026-12-23", content="反演噪声只用 2016-2021 年拟合区内 24 个月（每季 6 个月，事先固定）的 DEA 同月观测对估计，取格内方差，按季节和覆盖度分级。扣除方法为：分辨率影响 × (1 − 噪声方差 ÷ 格内总方差)，下限为 0。", reason="格内方差才会抬高乙；按方差占比扣除不依赖具体公式，也不会扣成负值。24 个月已含 1.77 亿个格对。", type="规则具体化"),
    dict(id="A5", date="2026-12-23", content="梯度提升树的超参数网格先用 31/127 叶 × 200/600 棵，因选中边缘值，扩展到 7/15/31 叶 × 50/100/200/400 棵，最终仍为 31 叶 200 棵。", reason="避免最优值落在网格边缘。只用拟合期逐年留出的误差。", type="开发期调整"),
    dict(id="A6", date="2026-12-23", content="趋势斜率差阈值中，到 2026-11 的序列用 2001-2015 年同月平均补齐 2024-2026 年后再施加 ±T。", reason="阈值冻结时测试期 V310 尚未打开。", type="规则具体化"),
    dict(id="A7", date="2026-12-23", content="VJ143MA4 波段敏感性只到 2023 年；样点总覆盖度按上、中、下三层合成：1−(1−上层)(1−中层)(1−地面层)。", reason="下载范围只到 2023 年；协议没有规定分层合成方法。", type="规则具体化"),
    dict(id="A8", date="2026-12-23", content="S4 与 S3 的校正拟合月份相同，直接共用一套校正参数。S3、S4 另做目标为 C6 调整到 C6.1 的线性和分位数校正，作敏感性分析；主判据不变。若两种目标结论不同，写明由版本差异造成。S1 的跳变窗口全在 C6 内，S2 跨两个版本，不做此项。", reason="协议 4.5 表中两者的拟合期一致；协议 8.3 要求报告版本调整后的结果。", type="规则具体化"),
    dict(id="A9", date="2026-12-23", content="旱后恢复时间只用切换后的月份计算 3 个月滑动距平，最早可取值为切换后第 2 个月。参照与拼接序列用同一口径。", reason="协议写明“切换后 3 个月滑动距平”。试跑代码曾把切换前两个月计入，两者最多差 2 个月。", type="规则具体化"),
    dict(id="A10", date="2026-12-23", content="侵蚀计算中，30 m C 的短缺测在 ln C 上插值；其余产品先插值覆盖度再算 C。", reason="两种插值口径一致，避免把插值差别算成分辨率影响。预演时发现，未看测试结果。", type="规则具体化"),
    dict(id="A11", date="2026-12-23", content="增加两项辅助对照：只用 NDVI 的线性模型；把 NOAA-20 模型直接用于 S-NPP 的 VNP43IA4。都只用 2022-2023 年非留出流域。", reason="协议第 2 节规定 VNP43 和 NDVI 只作辅助对照，此前没有实现。", type="补齐协议内容"),
    dict(id="A12", date="2026-12-23", content="冻结前改动代码：支持 AIP_OUT 输出目录，限制线程和进程数，修正 check_erosion.py 的比较精度，增加 run.py、s3c_controls.py 和 s11_figures.py。阈值、公式和选模结果用改动后的代码在独立目录重算核对，记录见 checks/development_rerun.json。", reason="供程序自动重跑。", type="工程改动"),
    dict(id="A13", date="2026-12-23", content="留出流域只有 5 个，98.3% 自助区间的实际覆盖率可能低于名义值（试跑模拟约 93%）。判据不变，接近界限的判定不下强结论。", reason="试跑报告第 6 节第 2 条。", type="解释限制")]


def environment():
    import platform, importlib, psutil
    v = {m: importlib.import_module(m).__version__ for m in ("numpy", "scipy", "pandas", "rasterio", "numba", "lightgbm", "netCDF4")}
    return dict(python=sys.version.split()[0], executable=sys.executable, platform=platform.platform(), logical_cpus=os.cpu_count(), memory_gb=round(psutil.virtual_memory().total / 2 ** 30), GDAL=rio.__gdal_version__, **v)


def inventory():
    items = [THRESH, FORMULA, RES / "splice_choice.json", RES / "viirs_model_choice.json", RES / "noise_model.json", CONFIG, AMEND, REQ / "protocol.json", REQ / "protocol.md", DATA / "SHA256.csv"]
    items += sorted((WORK / "models").glob("*.pkl")) + sorted(WORK.glob("splice_par_*.pkl"))
    return {p.as_posix(): sha(p) for p in items}


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "freeze":
        assert not OPENED.exists(), "test period already open"
        save(CONFIG, CFG)
        save(AMEND, dict(run=RUN, rule="protocol section 9", before_test_opened=A, after_test_opened=[]))
        save(RES / "environment.json", environment())
        save(FREEZE, dict(run=RUN, utc=now(), thresholds_sha256=sha(THRESH), formula_sha256=sha(FORMULA), code=code_hashes(), files=inventory()))
        print(read(FREEZE)["utc"], len(read(FREEZE)["code"]), "scripts", len(read(FREEZE)["files"]), "files")
    elif cmd == "open":
        f = read(FREEZE)
        assert not OPENED.exists(), "test period can be opened only once"
        changed = [k for k, v in {**{(CODE / n).as_posix(): h for n, h in f["code"].items()}, **f["files"]}.items() if sha(k) != v]
        assert not changed and set(f["code"]) == set(code_hashes()), changed
        save(OPENED, dict(run=RUN, utc=now(), freeze_utc=f["utc"], freeze_sha256=sha(FREEZE), thresholds_frozen_utc=read(THRESH)["frozen_utc"], opened="V310, DEA, fusion and VIIRS for 2024-01 to 2026-11, held-out basins in all years, SEED monthly C"))
        print(read(OPENED))
    else:
        f = read(FREEZE)
        cur = code_hashes()
        print("changed since freeze:", [k for k in cur if f["code"].get(k) != cur[k]], "| thresholds intact:", f["thresholds_sha256"] == sha(THRESH), "| open:", test_open())
