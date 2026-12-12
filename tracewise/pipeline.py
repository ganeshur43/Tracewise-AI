"""End-to-end single-scenario pipeline used by the API (no web dependencies)."""

from __future__ import annotations

import json
import uuid
from functools import lru_cache

import numpy as np

from . import rca
from .benchmark import PREFIX, groups, make_split
from .config import resolve_benchmark_path
from .database import session_scope
from .detectors import IForestDetector, StatDetector, ThresholdDetector, debounce
from .models import Alert, Evidence, Incident, ScenarioRun
from .simulator import EDGES, FAULTS, SERVICES, F, generate


@lru_cache(maxsize=1)
def _models():
    # Match benchmark.py: train detector fitting on train prefixes, and IF validation threshold
    # on the benchmark validation prefix. This keeps pipeline and reported benchmark aligned.
    train = make_split(0, 3, 4, 0)
    val = make_split(100_000, 3, 6, 4)
    normals = [s.data[:, :PREFIX] for s in train]
    val_normals = [s.data[:, :PREFIX] for s in val]
    return (
        ThresholdDetector().fit(normals),
        StatDetector(),
        IForestDetector(seed=0).fit(normals, val_normals),
    )


def _weights():
    p = resolve_benchmark_path()
    if p.exists():
        w = json.loads(p.read_text())["tuned_weights"]
        return (w["wa"], w["wt"], w["wd"], w["we"])
    return rca.DEFAULT_W


def run_scenario(
    fault: str | None, seed: int = 7, burst: bool = False, severity: float | None = None
) -> dict:
    if fault is not None and fault not in FAULTS:
        raise ValueError(f"unknown fault {fault!r}; choose from {sorted(FAULTS)}")
    thr, stat, iforest = _models()
    sc = generate(seed, fault, burst, severity=severity)
    run_id = str(uuid.uuid4())
    truth = dict(root=sc.root, start=sc.start, end=sc.end, burst=burst)

    Z = stat.zscores(sc.data)
    flags = {
        "threshold": thr.detect(sc.data)[1],
        "statistical": debounce(Z.max(axis=2) > 6),
        "isolation_forest": iforest.detect(sc.data)[1],
    }
    gs = groups(flags["statistical"].any(axis=0))
    incidents = []

    with session_scope() as db:
        db.add(
            ScenarioRun(
                id=run_id, fault=fault, seed=seed, burst=burst, synthetic_truth=truth
            )
        )
        for i, (a, b) in enumerate(gs):
            ev = rca.extract_evidence(Z, a)
            order, R = rca.rank(ev, _weights())
            suspect_payload = rca.explain(ev, order, R, a)
            affected = [
                SERVICES[j]
                for j in np.where(flags["statistical"][:, a : b + 1].any(axis=1))[0]
            ]
            incident_id = f"INC-{uuid.uuid4()}"
            for rank, suspect in enumerate(suspect_payload):
                evidence_id = f"EV-{uuid.uuid4()}"
                suspect["evidence_id"] = evidence_id
                db.add(
                    Evidence(
                        evidence_id=evidence_id,
                        incident_id=incident_id,
                        service=suspect["service"],
                        rank=rank + 1,
                        score=suspect["score"],
                        components=suspect["components"],
                        payload={
                            k: v
                            for k, v in suspect.items()
                            if k not in ("score", "components")
                        },
                    )
                )

            incident = dict(
                id=incident_id,
                scenario_run_id=run_id,
                detected_at=int(a),
                last_alert=int(b),
                severity="critical" if len(affected) >= 3 else "warning",
                status="open",
                affected=affected,
                suspects=suspect_payload,
            )
            incidents.append(incident)
            db.add(
                Incident(
                    id=incident_id,
                    scenario_run_id=run_id,
                    detected_at=int(a),
                    last_alert=int(b),
                    severity=incident["severity"],
                    status="open",
                    affected=affected,
                    suspects=suspect_payload,
                )
            )
            for detector, matrix in flags.items():
                ticks = np.where(matrix.any(axis=0))[0]
                alert_services = [
                    SERVICES[j] for j in np.where(matrix[:, a : b + 1].any(axis=1))[0]
                ]
                if ticks.size:
                    db.add(
                        Alert(
                            incident_id=incident_id,
                            detector=detector,
                            tick=int(ticks[0]),
                            affected_services=alert_services,
                        )
                    )

    return dict(
        synthetic=True,
        scenario_run_id=run_id,
        fault=fault,
        truth=truth,
        services=SERVICES,
        edges=[list(e[:2]) for e in EDGES],
        series={
            s: dict(
                p95=sc.data[i, :, F["p95"]].round(1).tolist(),
                err=sc.data[i, :, F["err"]].round(4).tolist(),
            )
            for i, s in enumerate(SERVICES)
        },
        alerts={
            k: [SERVICES[j] for j in np.where(v.any(axis=1))[0]]
            for k, v in flags.items()
        },
        incidents=incidents,
    )
