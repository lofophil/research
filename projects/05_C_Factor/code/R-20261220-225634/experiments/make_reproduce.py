"""Write reproduce.json: one command that repeats the whole experiment in AIP_OUT and the numbers to compare.

    python -I make_reproduce.py MINUTES      MINUTES: measured duration of the independent full rerun
Every metric points to results.json -> key, which s10_results.py fills from the tables.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def tolerance(name):
    """Absolute tolerances, far below every decision limit of the protocol (T = 2.33 points, 5 % and 90 % of area)."""
    for tag, t in (("cover_", .01), ("skill", .001), ("C_", .001), ("erosion_change_pct", .05), ("exceed_change_pts", .01), ("exceed_pct", .01), ("cross_pct", .01), ("dice", .001), ("pass_area", .001), ("jump", .01), ("clear_observations", .001), ("area", .001), ("erosion_", 1e-4)):
        if tag in name:
            return t
    return .001


def main(minutes):
    r = read(RES / "results.json")
    metrics = []
    for group, d in r["key"].items():
        for k, v in d.items():
            if v is None or "version_adjusted" in k:
                continue
            metrics.append(dict(name=f"{group}: {k.replace('_', ' ')}", file="results.json", key=f"key.{group}.{k}", tolerance=1e-6 if group == "thresholds" else tolerance(k), relative=False))
    for c in ("DEA", "fusion"):
        i = next(i for i, q in enumerate(r["hypotheses"]["H1"]["rows"]) if q["candidate"] == c and q["cover_classes_by"] == "mean_of_both")
        for k in ("season_range", "landuse_range", "low_minus_max_other"):
            metrics.append(dict(name=f"H1 {c}: {k.replace('_', ' ')}", file="results.json", key=f"hypotheses.H1.rows.{i}.{k}", tolerance=.01, relative=False))
    for i, q in enumerate(r["hypotheses"]["H3"]["rows"]):
        for k, t in (("exceed_change_pts", .01), ("hotspot_shift", .001), ("hotspot_shift_noise_corrected", .001), ("shift_lo_corrected", .002), ("shift_lo_corrected_redefined", .002)):
            metrics.append(dict(name=f"H3 {q['formula']} {q['candidate']}: {k.replace('_', ' ')}", file="results.json", key=f"hypotheses.H3.rows.{i}.{k}", tolerance=t, relative=False))

    for i, q in enumerate(r["hypotheses"]["H2"]["rows"]):
        metrics.append(dict(name=f"H2 {q['candidate']}, {q['test']} test, {q['background_used']} background: version background", file="results.json", key=f"hypotheses.H2.rows.{i}.background", tolerance=.0002, relative=False))
    for q in ("lowest", "highest"):
        metrics.append(dict(name=f"trend test: {q} power at a correlation like that of the NSW units", file="results.json", key=f"trend_test.power_at_nsw_correlation.{q}", tolerance=.01, relative=False))
    metrics.append(dict(name="trend test: largest false-positive rate, registered", file="results.json", key="trend_test.candidates.registered.largest_false_positive_rate", tolerance=.01, relative=False))
    metrics.append(dict(name="trend test: largest false-positive rate, test used", file="results.json", key="trend_test.candidates.corrected_t_eff.largest_false_positive_rate", tolerance=.01, relative=False))

    def look(key):
        x = r
        for p in key.split("."):
            x = x[int(p)] if isinstance(x, list) else x[p]
        return x
    assert all(isinstance(look(m["key"]), (int, float)) for m in metrics)
    save(CODE.parent / "reproduce.json", dict(
        commands=[dict(python="python", script="experiments/run.py", args=["all"])], metrics=metrics, gpu=False, minutes=minutes,
        note="从原始和预处理数据完整重跑：公式、阈值、VIIRS 选模、衔接选法、冻结、打开测试期、最终分析、事后复核（保留时间依赖的趋势检验、逐月有效格门槛、逐年跨阈值、DEA 口径对照等）、图表和独立复算。全部输出写入 AIP_OUT（须为新的空目录），过程文件实测约 70 GB，重跑结束时自动删除。"
             "数据从项目目录的 01_Raw_Data 和 02_Processed_Data 只读读取。最多 48 个进程。分钟数为本机一次独立重跑的实测值。中断后用同一目录重跑会从未完成的阶段继续。CSIRO 融合产品仅限内部分析。"))
    print(len(metrics), "metrics")


if __name__ == "__main__":
    main(int(sys.argv[1]))
