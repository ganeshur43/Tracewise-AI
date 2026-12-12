"""Synthetic e-commerce microservice telemetry simulator with ground-truth fault labels.

ALL DATA IS SYNTHETIC. One tick = 1 second. Metrics are generated from a service call graph
so that latency/errors propagate from callees to callers (with a 1-tick lag), which is what
makes root-cause ranking non-trivial: symptoms appear upstream of the real cause.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SERVICES = ["gateway", "user", "product", "order", "inventory", "payment", "database"]
IDX = {s: i for i, s in enumerate(SERVICES)}
# (caller, callee, calls per caller request)
EDGES = [
    ("gateway", "user", 0.3),
    ("gateway", "product", 0.6),
    ("gateway", "order", 0.1),
    ("order", "inventory", 1.0),
    ("order", "payment", 1.0),
    ("inventory", "database", 1.0),
    ("payment", "database", 1.0),
    ("product", "database", 0.5),
    ("user", "database", 1.0),
]
FEATURES = [
    "p50",
    "p95",
    "p99",
    "rps",
    "err",
    "timeouts",
    "cpu",
    "mem",
    "pool",
    "self_p95",
    "downstream",
    "own_err",
    "net",
]
F = {f: i for i, f in enumerate(FEATURES)}
SELF_MS = dict(
    gateway=8, user=15, product=20, order=25, inventory=12, payment=60, database=10
)
CAP = dict(
    gateway=250, user=120, product=200, order=60, inventory=60, payment=60, database=400
)
FAULTS = {  # fault type -> root-cause service
    "payment_latency": "payment",
    "db_pool_exhaustion": "database",
    "cpu_saturation": "order",
    "memory_pressure": "product",
    "http_500": "inventory",
    "network_delay": "inventory",
    "service_unavailable": "payment",
}
T_DEFAULT = 600


@dataclass
class Scenario:
    data: np.ndarray  # (S, T, F)
    fault: str | None  # fault type or None
    root: str | None
    start: int | None
    end: int | None
    burst: bool
    seed: int


def _children(s):
    return [(c, r) for p, c, r in EDGES if p == s]


def _leaf_first():
    order, seen = [], set()

    def visit(s):
        if s in seen:
            return
        seen.add(s)
        for c, _ in _children(s):
            visit(c)
        order.append(s)

    visit("gateway")
    return order


def _lag(x):
    return np.concatenate([x[:1], x[:-1]])


def generate(
    seed: int,
    fault: str | None = None,
    burst: bool = False,
    T: int = T_DEFAULT,
    severity: float | None = None,
) -> Scenario:
    rng = np.random.default_rng(seed)
    t = np.arange(T)
    start = int(rng.integers(200, 360)) if fault else None
    end = start + 120 if fault else None
    ramp = np.zeros(T)
    if fault:
        # severity in [0.15, 1]: mild faults are deliberately hard to see.
        # Callers may explicitly select severity; training/benchmarks retain random severity.
        if severity is not None:
            if not 0.15 <= severity <= 1.0:
                raise ValueError("severity must be between 0.15 and 1.0")
            sev = float(severity)
        else:
            sev = rng.uniform(0.15, 1.0)
        ramp[start:end] = sev * np.minimum(1.0, (np.arange(end - start) + 1) / 8)
    gw = 100 * (1 + 0.2 * np.sin(2 * np.pi * t / 300 + rng.uniform(0, 6))) + rng.normal(
        0, 4, T
    )
    if burst:
        b0 = int(rng.integers(200, 380))
        gw[b0 : b0 + 100] *= 2.5
    rps = {"gateway": gw}
    for s in reversed(_leaf_first()):  # callers before callees
        if s != "gateway":
            rps[s] = sum(rps[p] * r for p, c, r in EDGES if c == s)
    root = FAULTS.get(fault)
    own_lat = {s: np.zeros(T) for s in SERVICES}
    own_err = {s: np.zeros(T) for s in SERVICES}
    cpu = {s: 0.35 + 0.1 * rps[s] / CAP[s] + rng.normal(0, 0.02, T) for s in SERVICES}
    mem = {s: 0.45 + rng.normal(0, 0.015, T) for s in SERVICES}
    pool = {s: 0.3 + 0.2 * rps[s] / CAP[s] + rng.normal(0, 0.02, T) for s in SERVICES}
    net = {s: np.abs(rng.normal(0, 0.5, T)) for s in SERVICES}
    net_lat = {s: np.zeros(T) for s in SERVICES}
    if fault == "payment_latency":
        own_lat["payment"] += 900 * ramp
        own_err["payment"] += 0.12 * ramp
    elif fault == "db_pool_exhaustion":
        pool["database"] = pool["database"] + (0.98 - pool["database"]) * ramp
        own_lat["database"] += 700 * ramp
        own_err["database"] += 0.08 * ramp
    elif fault == "cpu_saturation":
        cpu["order"] = cpu["order"] + (0.97 - cpu["order"]) * ramp
        own_lat["order"] += 600 * ramp
    elif fault == "memory_pressure":
        mem["product"] = mem["product"] + (0.95 - mem["product"]) * ramp
        own_lat["product"] += 250 * ramp
        own_err["product"] += 0.02 * ramp
    elif fault == "http_500":
        own_err["inventory"] += 0.35 * ramp
        own_lat["inventory"] += 30 * ramp
    elif fault == "network_delay":
        net_lat["inventory"] += 500 * ramp
        net["inventory"] = net["inventory"] + 25 * ramp
    elif fault == "service_unavailable":
        own_err["payment"] += 0.85 * ramp
        own_lat["payment"] += 300 * ramp
    selfp, incl, ds, errs = {}, {}, {}, {}
    for s in _leaf_first():
        util = rps[s] / CAP[s]
        selfp[s] = (
            SELF_MS[s]
            * 1.8
            * (1 + 2 * np.clip(util, 0, 3) ** 4)
            * rng.lognormal(0, 0.08, T)
            + own_lat[s]
        )
        d, e = np.zeros(T), np.zeros(T)
        for c, r in _children(s):
            d += _lag(incl[c]) * r**0.5
            e += _lag(errs[c]) * r * 0.7
        ds[s] = d
        incl[s] = (selfp[s] + d + net_lat[s]) * rng.lognormal(0, 0.05, T)
        errs[s] = np.clip(0.004 + own_err[s] + e + rng.normal(0, 0.0015, T), 0, 1)
    X = np.zeros((len(SERVICES), T, len(FEATURES)))
    for s in SERVICES:
        i, p95 = IDX[s], incl[s]
        X[i, :, F["p95"]] = p95
        X[i, :, F["p50"]] = p95 * 0.55 * rng.lognormal(0, 0.04, T)
        X[i, :, F["p99"]] = p95 * 1.7 * rng.lognormal(0, 0.06, T)
        X[i, :, F["rps"]] = rps[s]
        X[i, :, F["err"]] = errs[s]
        X[i, :, F["timeouts"]] = rng.poisson(
            np.clip(rps[s] * errs[s] * 0.3 + (p95 > 1000) * 2 + net[s] * 0.02, 0, None)
        )
        X[i, :, F["cpu"]] = np.clip(cpu[s], 0, 1)
        X[i, :, F["mem"]] = np.clip(mem[s], 0, 1)
        X[i, :, F["pool"]] = np.clip(pool[s], 0, 1)
        X[i, :, F["self_p95"]] = selfp[s]
        X[i, :, F["downstream"]] = ds[s]
        X[i, :, F["own_err"]] = np.clip(
            0.003 + own_err[s] + rng.normal(0, 0.001, T), 0, 1
        )
        X[i, :, F["net"]] = net[s]
    return Scenario(X, fault, root, start, end, burst, seed)


def generate_cascade(
    seed: int, faults: list[str], burst: bool = False, T: int = T_DEFAULT
) -> Scenario:
    """Synthetic cascading scenario: combine independent simulator inputs for evaluation only.

    This deliberately does not change the 7 original fault scenarios or benchmark splits.
    """
    if not faults:
        raise ValueError("faults must not be empty")
    unknown = [fault for fault in faults if fault not in FAULTS]
    if unknown:
        raise ValueError(f"unknown fault(s): {unknown}")
    scenarios = [
        generate(seed + i * 100, fault, burst, T=T) for i, fault in enumerate(faults)
    ]
    combined = scenarios[0].data.copy()
    for scenario in scenarios[1:]:
        combined = combined + (scenario.data - generate(seed, None, False, T=T).data)
    truth_start = min(s.start for s in scenarios if s.start is not None)
    truth_end = max(s.end for s in scenarios if s.end is not None)
    return Scenario(
        combined,
        "+".join(faults),
        ",".join(s.root for s in scenarios if s.root),
        truth_start,
        truth_end,
        burst,
        seed,
    )
