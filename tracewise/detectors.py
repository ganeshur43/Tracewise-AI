"""Anomaly detectors. Each returns per-service per-tick scores and boolean flags (S, T).

A flag is raised only after `K` consecutive over-threshold ticks (debouncing).
"""

from __future__ import annotations

import numpy as np
from sklearn.ensemble import IsolationForest

from .simulator import SERVICES, F

K = 3
STAT_FEATS = [
    "p95",
    "err",
    "timeouts",
    "cpu",
    "mem",
    "pool",
    "self_p95",
    "own_err",
    "net",
]
IF_FEATS = [
    "p95",
    "p99",
    "rps",
    "err",
    "timeouts",
    "cpu",
    "mem",
    "pool",
    "self_p95",
    "own_err",
    "net",
]


REL_FLOOR = 0.10  # never treat <10% relative wobble as meaningful
ABS_FLOOR = np.array(
    [
        {
            "p95": 5.0,
            "err": 0.004,
            "timeouts": 2.0,
            "cpu": 0.03,
            "mem": 0.03,
            "pool": 0.05,
            "self_p95": 3.0,
            "own_err": 0.004,
            "net": 1.0,
        }[f]
        for f in STAT_FEATS
    ]
)


def debounce(raw: np.ndarray, k: int = K) -> np.ndarray:
    out = np.zeros_like(raw, dtype=bool)
    run = np.zeros(raw.shape[0], dtype=int)
    for t in range(raw.shape[1]):
        run = np.where(raw[:, t], run + 1, 0)
        out[:, t] = run >= k
    return out


class ThresholdDetector:
    """Static SLO thresholds: latency > 3x training-median p95, or err/cpu/mem/pool above fixed limits."""

    name = "threshold"

    def fit(self, normals: list[np.ndarray]):
        cat = np.concatenate(normals, axis=1)
        self.slo = 3 * np.median(cat[:, :, F["p95"]], axis=1)
        return self

    def score(self, X):
        r = X[:, :, F["p95"]] / self.slo[:, None]
        r = np.maximum(r, X[:, :, F["err"]] / 0.05)
        for f, lim in (("cpu", 0.9), ("mem", 0.9), ("pool", 0.9)):
            r = np.maximum(r, X[:, :, F[f]] / lim)
        return r

    def detect(self, X):
        s = self.score(X)
        return s, debounce(s > 1.0)


def rolling_robust_z(X: np.ndarray, feats=STAT_FEATS, win: int = 150, warm: int = 40):
    """Per-service, per-feature robust z-score vs trailing median/MAD.
    Baseline excludes ticks already flagged (so a long incident does not become 'normal')."""
    S, T, _ = X.shape
    fi = [F[f] for f in feats]
    Z = np.zeros((S, T, len(fi)))
    flagged = np.zeros((S, T), dtype=bool)
    for t in range(warm, T):
        for s in range(S):
            lo = max(0, t - win)
            hist = X[s, lo:t][:, fi][~flagged[s, lo:t]]
            if len(hist) < warm:
                continue
            med = np.median(hist, axis=0)
            mad = 1.4826 * np.median(np.abs(hist - med), axis=0)
            scale = np.maximum(mad, np.maximum(REL_FLOOR * np.abs(med), ABS_FLOOR))
            Z[s, t] = (X[s, t, fi] - med) / scale
        flagged[:, t] = debounce_tail(Z[:, : t + 1].max(axis=2) > 6)
    return Z


def debounce_tail(raw: np.ndarray, k: int = K) -> np.ndarray:
    return (
        raw[:, -k:].all(axis=1) if raw.shape[1] >= k else np.zeros(raw.shape[0], bool)
    )


class StatDetector:
    name = "statistical"

    def fit(self, normals):
        return self

    def zscores(self, X):
        return rolling_robust_z(X)

    def detect(self, X):
        sc = self.zscores(X).max(axis=2)
        return sc, debounce(sc > 6)


class StreamingThresholdDetector:
    """Tick-by-tick threshold detector with the same SLOs and k=3 debounce."""

    def __init__(self):
        self.runs = None
        self.slo = None

    def fit(self, normals: list[np.ndarray]):
        cat = np.concatenate(normals, axis=1)
        self.slo = 3 * np.median(cat[:, :, F["p95"]], axis=1)
        self.runs = np.zeros(len(SERVICES), dtype=int)
        return self

    def update(self, tick: np.ndarray):
        r = tick[:, F["p95"]] / self.slo
        r = np.maximum(r, tick[:, F["err"]] / 0.05)
        for f, lim in (("cpu", 0.9), ("mem", 0.9), ("pool", 0.9)):
            r = np.maximum(r, tick[:, F[f]] / lim)
        raw = r > 1.0
        self.runs = np.where(raw, self.runs + 1, 0)
        return r, self.runs >= K


class StreamingStatDetector:
    """Streaming robust-z detector matching the batch rolling baseline contract."""

    def __init__(self, win: int = 150, warm: int = 40):
        self.win = win
        self.warm = warm
        self.history: list[np.ndarray] = []
        self.flagged_history: list[np.ndarray] = []
        self.runs = np.zeros(len(SERVICES), dtype=int)

    def reset(self):
        self.history = []
        self.flagged_history = []
        self.runs = np.zeros(len(SERVICES), dtype=int)

    def update(self, tick: np.ndarray):
        tick_index = len(self.history)
        z = np.zeros((len(SERVICES), len(STAT_FEATS)))
        raw = np.zeros(len(SERVICES), dtype=bool)

        if tick_index >= self.warm:
            lo = max(0, tick_index - self.win)
            fi = [F[f] for f in STAT_FEATS]
            for s in range(len(SERVICES)):
                past = [
                    i for i in range(lo, tick_index) if not self.flagged_history[i][s]
                ]
                if len(past) < self.warm:
                    continue
                values = np.stack([self.history[i][s, fi] for i in past])
                med = np.median(values, axis=0)
                mad = 1.4826 * np.median(np.abs(values - med), axis=0)
                scales = np.maximum(mad, np.maximum(REL_FLOOR * np.abs(med), ABS_FLOOR))
                z[s] = (tick[s, fi] - med) / scales
                raw[s] = z[s].max() > 6

        self.runs = np.where(raw, self.runs + 1, 0)
        flagged = self.runs >= K
        self.history.append(tick.copy())
        self.flagged_history.append(flagged.copy())
        return z, flagged


class IForestDetector:
    name = "isolation_forest"

    def __init__(self, seed: int = 0):
        self.seed = seed
        self.fi = [F[f] for f in IF_FEATS]

    def _prep(self, x):
        x = x[:, self.fi].copy()
        for j, f in enumerate(IF_FEATS):
            if f in ("p95", "p99", "self_p95", "rps", "timeouts", "net"):
                x[:, j] = np.log1p(x[:, j])
        return x

    def fit(self, normals, val_normals=None):
        self.models, self.mu, self.sd, self.thr = [], [], [], []
        for s in range(len(SERVICES)):
            tr = np.concatenate([self._prep(n[s]) for n in normals])
            mu, sd = tr.mean(0), tr.std(0) + 1e-6
            m = IsolationForest(n_estimators=200, random_state=self.seed).fit(
                (tr - mu) / sd
            )
            self.models.append(m)
            self.mu.append(mu)
            self.sd.append(sd)
            ref = np.concatenate([self._prep(n[s]) for n in (val_normals or normals)])
            self.thr.append(np.quantile(-m.score_samples((ref - mu) / sd), 0.998))
        self.thr = np.array(self.thr)
        return self

    def score(self, X):
        return np.stack(
            [
                -self.models[s].score_samples(
                    (self._prep(X[s]) - self.mu[s]) / self.sd[s]
                )
                for s in range(X.shape[0])
            ]
        )

    def detect(self, X):
        sc = self.score(X)
        return sc, debounce(sc > self.thr[:, None])
