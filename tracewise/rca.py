"""Dependency-aware root-cause ranking.

R(s) = wa*A(s) + wt*T(s) + wd*D(s) + we*E(s)

A  anomaly severity  : squash(max robust-z of inclusive p95 / err / timeouts), scaled to [0,1] by max over services
T  temporal ordering : exp(-(onset_s - earliest_onset)/tau); 0 if the service never became anomalous
D  dependency        : (1 - fraction of s's callees that are anomalous) * (0.5 + 0.5 * fraction of callers anomalous)
                       (a service whose dependencies are healthy but whose callers are hurt is a better candidate)
E  own-evidence      : squash(max robust-z of signals attributable to s itself: self-time from traces, own-error spans,
                       cpu, mem, connection-pool, network retransmits)

This is a heuristic ranking, NOT a causal proof. Output is a ranked list of suspects with evidence.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

from .detectors import STAT_FEATS
from .simulator import EDGES, IDX, SERVICES

SI = {f: i for i, f in enumerate(STAT_FEATS)}
SYMPTOM = ["p95", "err", "timeouts"]
OWN = ["self_p95", "own_err", "cpu", "mem", "pool", "net"]
TAU = 5.0
ANOM_Z = 4.0
DEFAULT_W = (0.25, 0.25, 0.2, 0.3)


def _squash(z, half=10.0):
    z = np.clip(z, 0, None)
    return z / (z + half)


@dataclass
class Evidence:
    A: np.ndarray
    T: np.ndarray
    D: np.ndarray
    E: np.ndarray
    onset: np.ndarray  # tick or -1
    top_signal: list  # strongest own signal per service
    zmax: np.ndarray  # (S, nfeat) max z in window


def extract_evidence(Z: np.ndarray, td: int, pre: int = 20, post: int = 40) -> Evidence:
    S, T, _ = Z.shape
    lo, hi = max(0, td - pre), min(T, td + post)
    W = Z[:, lo:hi]
    zmax = W.max(axis=1)
    sym = W[:, :, [SI[f] for f in SYMPTOM]].max(axis=2)
    own = W[:, :, [SI[f] for f in OWN]].max(axis=2)
    anom = np.maximum(sym, own) > ANOM_Z
    onset = np.array(
        [lo + int(np.argmax(anom[s])) if anom[s].any() else -1 for s in range(S)]
    )
    A = _squash(sym.max(axis=1))
    A = A / A.max() if A.max() > 0 else A
    E = _squash(own.max(axis=1))
    E = E / E.max() if E.max() > 0 else E
    valid = onset >= 0
    Tt = np.zeros(S)
    if valid.any():
        Tt[valid] = np.exp(-(onset[valid] - onset[valid].min()) / TAU)
    isan = valid.astype(float)
    D = np.zeros(S)
    for s, name in enumerate(SERVICES):
        callees = [IDX[c] for p, c, _ in EDGES if p == name]
        callers = [IDX[p] for p, c, _ in EDGES if c == name]
        fc = np.mean([isan[c] for c in callees]) if callees else 0.0
        fp = np.mean([isan[p] for p in callers]) if callers else 0.0
        D[s] = isan[s] * (1 - fc) * (0.5 + 0.5 * fp)
    top = [
        OWN[int(np.argmax(W[s][:, [SI[f] for f in OWN]].max(axis=0)))] for s in range(S)
    ]
    return Evidence(A, Tt, D, E, onset, top, zmax)


def rank(ev: Evidence, w=DEFAULT_W):
    R = w[0] * ev.A + w[1] * ev.T + w[2] * ev.D + w[3] * ev.E
    return [SERVICES[i] for i in np.argsort(-R, kind="stable")], R


def rank_baseline_severity(ev: Evidence):
    return [SERVICES[i] for i in np.argsort(-ev.A, kind="stable")]


def rank_baseline_earliest(ev: Evidence):
    key = np.where(ev.onset >= 0, ev.onset, 10**9) - 1e-3 * ev.A
    return [SERVICES[i] for i in np.argsort(key, kind="stable")]


def tune_weights(evs: list[Evidence], roots: list[str], step: float = 0.1):
    grid = np.arange(0, 1 + 1e-9, step)
    best, bw = (-1, -1), DEFAULT_W
    for a, t, d in itertools.product(grid, grid, grid):
        e = 1 - a - t - d
        if e < -1e-9:
            continue
        w = (a, t, d, max(e, 0))
        top1 = top3 = 0
        for ev, r in zip(evs, roots):
            order, _ = rank(ev, w)
            top1 += order[0] == r
            top3 += r in order[:3]
        if (top1, top3) > best:
            best, bw = (top1, top3), w
    return bw


def explain(
    ev: Evidence, order: list[str], R: np.ndarray, td: int, k: int = 3
) -> list[dict]:
    """Evidence-backed explanation: every statement is derived from measured (synthetic) signals."""
    out = []
    for name in order[:k]:
        s = IDX[name]
        lines = []
        if ev.onset[s] >= 0:
            lines.append(
                f"anomaly onset at t={ev.onset[s]}s ({ev.onset[s] - td:+d}s vs alert)"
            )
        lines.append(
            f"strongest own signal: {ev.top_signal[s]} (robust z={ev.zmax[s][SI[ev.top_signal[s]]]:.1f})"
        )
        callees = [c for p, c, _ in EDGES if p == name]
        bad = [c for c in callees if ev.onset[IDX[c]] >= 0]
        lines.append(
            "no anomalous downstream dependencies"
            if not bad
            else f"anomalous dependencies: {', '.join(bad)}"
        )
        out.append(
            {
                "service": name,
                "score": round(float(R[s]), 3),
                "components": {
                    "A": round(float(ev.A[s]), 2),
                    "T": round(float(ev.T[s]), 2),
                    "D": round(float(ev.D[s]), 2),
                    "E": round(float(ev.E[s]), 2),
                },
                "evidence": lines,
                "next_steps": _next_steps(ev.top_signal[s], name),
                "caveat": "Heuristic suspect ranking; correlation does not prove causation.",
            }
        )
    return out


def _next_steps(sig: str, svc: str) -> list[str]:
    return {
        "self_p95": [
            f"Inspect slow traces where time is spent inside {svc} (not in its callees)",
            f"Check recent deploys/config for {svc}",
        ],
        "own_err": [
            f"Review 5xx/exception logs in {svc}",
            "Compare error spans against recent deploys",
        ],
        "cpu": [
            f"Check CPU throttling/hot loops in {svc}",
            "Review autoscaling limits",
        ],
        "mem": [
            f"Check heap growth/GC pauses in {svc}",
            "Look for leaks or oversized caches",
        ],
        "pool": [
            f"Check connection-pool size/wait time for {svc}",
            "Look for long-running queries or leaked connections",
        ],
        "net": [
            f"Check network path/retransmits to {svc}",
            "Verify DNS, load-balancer and packet loss",
        ],
    }[sig]
