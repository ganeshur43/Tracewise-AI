"""Reproducible benchmark. Run: python -m tracewise.benchmark [--quick]

Splits (disjoint seeds, whole scenarios -> no adjacent-window leakage):
  train: detector fitting on the pre-fault (normal) prefix only
  val  : Isolation-Forest threshold + RCA weight tuning
  test : all reported numbers. Nothing is tuned on test.
All telemetry is synthetic; results describe the simulator, not production systems.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from . import rca
from .config import resolve_benchmark_path
from .detectors import IForestDetector, StatDetector, ThresholdDetector
from .simulator import FAULTS, generate

PREFIX = 190  # fault never starts before t=200, so [0, 190) is guaranteed normal
MARGIN = 20  # alerts up to 20s after fault end still count as attributable
GAP = 10


def make_split(seed0: int, per_fault: int, n_normal: int, n_burst: int):
    sc = []
    for i, f in enumerate(FAULTS):
        for j in range(per_fault):
            sc.append(generate(seed0 + i * 100 + j, f, burst=(j % 2 == 1)))
    sc += [generate(seed0 + 5000 + j) for j in range(n_normal)]
    sc += [generate(seed0 + 6000 + j, burst=True) for j in range(n_burst)]
    return sc


def groups(sys_flag: np.ndarray, gap: int = GAP):
    idx = np.where(sys_flag)[0]
    out = []
    for t in idx:
        if out and t - out[-1][1] <= gap:
            out[-1][1] = t
        else:
            out.append([t, t])
    return out


def eval_detector(flags_list, scs):
    tp_groups = all_groups = det = n_fault = 0
    delays, fp_ticks, normal_ticks = [], 0, 0
    first_alert = []
    for fl, sc in zip(flags_list, scs):
        sysf = fl.any(axis=0)
        gs = groups(sysf)
        all_groups += len(gs)
        T = sysf.shape[0]
        if sc.fault:
            n_fault += 1
            lo, hi = sc.start, sc.end + MARGIN
            ok = [g for g in gs if g[1] >= lo and g[0] <= hi]
            tp_groups += len(ok)
            first = None
            if ok:
                det += 1
                first = int(np.where(sysf[lo:hi])[0][0] + lo)
                delays.append(max(first - sc.start, 0))
            first_alert.append(first)
            mask = np.ones(T, bool)
            mask[lo : min(T, hi)] = False
            fp_ticks += int(sysf[mask].sum())
            normal_ticks += int(mask.sum())
        else:
            first_alert.append(None)
            fp_ticks += int(sysf.sum())
            normal_ticks += T
    prec = tp_groups / all_groups if all_groups else 1.0
    rec = det / n_fault if n_fault else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return dict(
        precision=round(prec, 3),
        recall=round(rec, 3),
        f1=round(f1, 3),
        false_positive_rate=round(fp_ticks / normal_ticks, 4),
        mean_detection_delay_s=round(float(np.mean(delays)), 1) if delays else None,
        median_detection_delay_s=round(float(np.median(delays)), 1) if delays else None,
        alert_groups=all_groups,
        faults=n_fault,
        detected=det,
    ), first_alert


def run(quick: bool = False, out_dir: str | None = None):
    out_path = Path(out_dir) if out_dir is not None else resolve_benchmark_path().parent
    t_all = time.time()
    per_fault_train, per_fault_val, per_fault_test, nn = (
        (2, 2, 3, 3) if quick else (3, 3, 6, 10)
    )
    train = make_split(0, per_fault_train, 4, 0)
    val = make_split(100_000, per_fault_val, 6, 4)
    test = make_split(1_000_000, per_fault_test, nn, nn)
    normals = [s.data[:, :PREFIX] for s in train]
    val_normals = [s.data[:, :PREFIX] for s in val]
    det = {
        "threshold": ThresholdDetector().fit(normals),
        "statistical": StatDetector().fit(normals),
        "isolation_forest": IForestDetector(seed=0).fit(normals, val_normals),
    }
    # Z-scores are shared between the statistical detector and RCA
    stat = det["statistical"]

    def analyse(scs):
        res = {k: [] for k in det}
        Zs = []
        for sc in scs:
            Z = stat.zscores(sc.data)
            Zs.append(Z)
            sc_stat = Z.max(axis=2)
            from .detectors import debounce

            res["statistical"].append(debounce(sc_stat > 6))
            res["threshold"].append(det["threshold"].detect(sc.data)[1])
            res["isolation_forest"].append(det["isolation_forest"].detect(sc.data)[1])
        return res, Zs

    # --- validation: tune RCA weights on val fault scenarios (detected by statistical detector)
    vres, vZ = analyse(val)
    _, vfirst = eval_detector(vres["statistical"], val)
    vev, vroots = [], []
    for sc, Z, td in zip(val, vZ, vfirst):
        if sc.fault and td is not None:
            vev.append(rca.extract_evidence(Z, td))
            vroots.append(sc.root)
    weights = rca.tune_weights(vev, vroots)

    # --- test
    tres, tZ = analyse(test)
    detection, firsts = {}, {}
    for k in det:
        detection[k], firsts[k] = eval_detector(tres[k], test)
    # throughput / latency on test set
    n_samples = sum(s.data.size for s in test)
    t0 = time.time()
    for sc in test[:10]:
        stat.zscores(sc.data)
    stat_sps = sum(s.data.size for s in test[:10]) / (time.time() - t0)
    t0 = time.time()
    for sc in test[:10]:
        det["isolation_forest"].detect(sc.data)
    if_sps = sum(s.data.size for s in test[:10]) / (time.time() - t0)

    methods = {
        "earliest_onset": [0, 0],
        "highest_severity": [0, 0],
        "dependency_aware_default_weights": [0, 0],
        "dependency_aware_tuned": [0, 0],
    }
    per_fault = {f: {"n": 0, "top1": 0, "top3": 0} for f in FAULTS}
    n_rca = 0
    lat = []
    for sc, Z, td in zip(test, tZ, firsts["statistical"]):
        if not sc.fault or td is None:
            continue
        n_rca += 1
        t0 = time.perf_counter()
        ev = rca.extract_evidence(Z, td)
        order, _ = rca.rank(ev, weights)
        lat.append((time.perf_counter() - t0) * 1000)
        for name, o in (
            ("earliest_onset", rca.rank_baseline_earliest(ev)),
            ("highest_severity", rca.rank_baseline_severity(ev)),
            ("dependency_aware_default_weights", rca.rank(ev)[0]),
            ("dependency_aware_tuned", order),
        ):
            methods[name][0] += o[0] == sc.root
            methods[name][1] += sc.root in o[:3]
        pf = per_fault[sc.fault]
        pf["n"] += 1
        pf["top1"] += order[0] == sc.root
        pf["top3"] += sc.root in order[:3]
    rca_res = {
        k: dict(top1=round(v[0] / n_rca, 3), top3=round(v[1] / n_rca, 3))
        for k, v in methods.items()
    }
    out = dict(
        note="Synthetic telemetry from tracewise.simulator. Numbers describe the simulator, not production.",
        quick=quick,
        split_sizes=dict(train=len(train), val=len(val), test=len(test)),
        test_fault_scenarios=sum(1 for s in test if s.fault),
        rca_evaluated_on=n_rca,
        tuned_weights=dict(
            zip(["wa", "wt", "wd", "we"], [round(float(x), 2) for x in weights])
        ),
        detection=detection,
        root_cause=rca_res,
        root_cause_per_fault=per_fault,
        performance=dict(
            statistical_samples_per_s=round(stat_sps),
            isolation_forest_samples_per_s=round(if_sps),
            rca_latency_ms_mean=round(float(np.mean(lat)), 3),
            total_test_samples=int(n_samples),
            runtime_s=round(time.time() - t_all, 1),
        ),
    )
    out_path.mkdir(parents=True, exist_ok=True)
    (out_path / "benchmark.json").write_text(json.dumps(out, indent=2, default=float))
    (out_path / "REPORT.md").write_text(report(out))
    return out


def report(o):
    L = [
        "# TraceWise AI benchmark report",
        "",
        f"_{o['note']}_",
        "",
        (
            f"Split sizes (scenarios): {o['split_sizes']}; test fault scenarios: {o['test_fault_scenarios']}; "
            f"RCA evaluated on {o['rca_evaluated_on']} detected faults."
        ),
        "",
        "## Detection (test set)",
        "",
        "| detector | precision | recall | F1 | FPR (tick) | mean delay s | median delay s |",
        "|---|---|---|---|---|---|---|",
    ]
    for k, d in o["detection"].items():
        L.append(
            f"| {k} | {d['precision']} | {d['recall']} | {d['f1']} | {d['false_positive_rate']} | "
            f"{d['mean_detection_delay_s']} | {d['median_detection_delay_s']} |"
        )
    L += [
        "",
        f"## Root-cause ranking (weights tuned on validation: {o['tuned_weights']})",
        "",
        "| method | top-1 | top-3 |",
        "|---|---|---|",
    ]
    for k, d in o["root_cause"].items():
        L.append(f"| {k} | {d['top1']} | {d['top3']} |")
    L += [
        "",
        "## Per-fault (tuned ranking)",
        "",
        "| fault | n | top-1 | top-3 |",
        "|---|---|---|---|",
    ]
    for f, d in o["root_cause_per_fault"].items():
        n = max(d["n"], 1)
        L.append(f"| {f} | {d['n']} | {d['top1'] / n:.2f} | {d['top3'] / n:.2f} |")
    p = o["performance"]
    L += [
        "",
        "## Performance (this machine, single process)",
        "",
        f"- statistical detector: {p['statistical_samples_per_s']:,} metric samples/s",
        f"- isolation forest scoring: {p['isolation_forest_samples_per_s']:,} metric samples/s",
        f"- RCA ranking latency: {p['rca_latency_ms_mean']} ms mean",
        f"- total benchmark runtime: {p['runtime_s']} s",
    ]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    out = run(a.quick, a.out)
    report_path = (
        Path(a.out) if a.out else resolve_benchmark_path().parent
    ) / "REPORT.md"
    print(report_path.read_text())
