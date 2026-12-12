"""One-at-a-time live scenario manager and WebSocket event hub."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import numpy as np

from .. import rca
from ..benchmark import PREFIX, make_split
from ..database import session_scope
from ..detectors import STAT_FEATS, K, StreamingStatDetector, StreamingThresholdDetector
from ..models import Alert, Evidence, Incident, ScenarioRun
from ..simulator import EDGES, FAULTS, SERVICES, F, generate


class ScenarioManager:
    def __init__(self, tick_interval: float = 1.0):
        self.tick_interval = tick_interval
        self.task: asyncio.Task[None] | None = None
        self.run_id: str | None = None
        self.status = "stopped"
        self.truth: dict[str, Any] | None = None
        self.config: dict[str, Any] | None = None
        self.subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

        train = make_split(0, 3, 4, 0)
        normals = [scenario.data[:, :PREFIX] for scenario in train]
        self.threshold = StreamingThresholdDetector().fit(normals)
        self.statistical = StreamingStatDetector()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.subscribers.discard(queue)

    async def publish(self, event: dict[str, Any]) -> None:
        event["synthetic"] = True
        for queue in tuple(self.subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def get_status(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "run_id": self.run_id,
            "config": self.config,
            "synthetic": True,
            "truth": self.truth,
        }

    async def start(
        self,
        fault: str | None,
        seed: int = 7,
        burst: bool = False,
        severity: float = 1.0,
        tick_interval: float | None = None,
    ) -> dict[str, Any]:
        if fault is not None and fault not in FAULTS:
            raise ValueError(f"unknown fault {fault!r}; choose from {sorted(FAULTS)}")
        if fault is None:
            severity = 1.0
        if self.task and not self.task.done():
            raise RuntimeError("a scenario is already running")

        interval = tick_interval if tick_interval is not None else self.tick_interval
        if interval <= 0:
            raise ValueError("tick_interval must be positive")

        scenario = generate(seed, fault, burst, severity=severity)
        self.run_id = str(uuid.uuid4())
        self.truth = {
            "root": scenario.root,
            "start": scenario.start,
            "end": scenario.end,
            "burst": burst,
            "severity": severity,
        }
        self.config = {
            "fault": fault,
            "seed": seed,
            "burst": burst,
            "severity": severity,
            "tick_interval": interval,
        }
        self.status = "running"

        with session_scope() as db:
            db.add(
                ScenarioRun(
                    id=self.run_id,
                    fault=fault,
                    seed=seed,
                    burst=burst,
                    synthetic_truth=self.truth,
                )
            )

        await self.publish(
            {
                "type": "scenario.started",
                "run_id": self.run_id,
                "config": self.config,
                "truth": self.truth,
                "services": SERVICES,
                "edges": [list(e[:2]) for e in EDGES],
            }
        )
        self.task = asyncio.create_task(self._run(scenario.data, fault, interval))
        return self.get_status()

    async def stop(self) -> dict[str, Any]:
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.status = "stopped"
        await self.publish(
            {
                "type": "scenario.stopped",
                "run_id": self.run_id,
                "reason": "operator_stop",
            }
        )
        return self.get_status()

    async def shutdown(self) -> None:
        await self.stop()

    async def _run(
        self, data: np.ndarray, unused_fault: str | None, interval: float
    ) -> None:
        self.statistical.reset()

        z_history = np.zeros((len(SERVICES), data.shape[1], len(STAT_FEATS)))
        active_incident: str | None = None
        last_alert_tick: int | None = None

        try:
            loop = asyncio.get_running_loop()
            next_tick_at = loop.time()
            for tick in range(data.shape[1]):
                tick_data = data[:, tick, :]
                _, threshold_flagged = self.threshold.update(tick_data)
                z, statistical_flagged = self.statistical.update(tick_data)
                z_history[:, tick, :] = z

                latest = {
                    service: {
                        "p50": round(float(tick_data[i, F["p50"]]), 2),
                        "p95": round(float(tick_data[i, F["p95"]]), 2),
                        "p99": round(float(tick_data[i, F["p99"]]), 2),
                        "rps": round(float(tick_data[i, F["rps"]]), 2),
                        "err": round(float(tick_data[i, F["err"]]), 5),
                        "cpu": round(float(tick_data[i, F["cpu"]]), 4),
                        "mem": round(float(tick_data[i, F["mem"]]), 4),
                        "pool": round(float(tick_data[i, F["pool"]]), 4),
                    }
                    for i, service in enumerate(SERVICES)
                }
                await self.publish(
                    {
                        "type": "scenario.tick",
                        "run_id": self.run_id,
                        "tick": tick,
                        "services": latest,
                    }
                )

                system_flagged = statistical_flagged.any()
                if system_flagged:
                    affected = [SERVICES[i] for i in np.where(statistical_flagged)[0]]
                    await self.publish(
                        {
                            "type": "scenario.alert",
                            "run_id": self.run_id,
                            "tick": tick,
                            "detector": "statistical",
                            "affected": affected,
                            "threshold_affected": [
                                SERVICES[i] for i in np.where(threshold_flagged)[0]
                            ],
                        }
                    )

                    if active_incident is None:
                        active_incident = f"INC-{uuid.uuid4()}"
                        ev = rca.extract_evidence(
                            z_history[:, : tick + 1, :], tick, post=0
                        )
                        order, scores = rca.rank(ev)
                        suspects = rca.explain(ev, order, scores, tick)
                        severity = "critical" if len(affected) >= 3 else "warning"
                        with session_scope() as db:
                            db.add(
                                Incident(
                                    id=active_incident,
                                    scenario_run_id=self.run_id,
                                    detected_at=tick,
                                    last_alert=tick,
                                    severity=severity,
                                    status="open",
                                    affected=affected,
                                    suspects=suspects,
                                )
                            )
                            for rank, suspect in enumerate(suspects):
                                evidence_id = f"EV-{uuid.uuid4()}"
                                suspect["evidence_id"] = evidence_id
                                db.add(
                                    Evidence(
                                        evidence_id=evidence_id,
                                        incident_id=active_incident,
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
                            db.add(
                                Alert(
                                    incident_id=active_incident,
                                    detector="statistical",
                                    tick=tick,
                                    affected_services=affected,
                                )
                            )
                        await self.publish(
                            {
                                "type": "incident.created",
                                "run_id": self.run_id,
                                "incident": {
                                    "id": active_incident,
                                    "detected_at": tick,
                                    "severity": severity,
                                    "status": "open",
                                    "affected": affected,
                                    "suspects": suspects,
                                },
                            }
                        )
                    last_alert_tick = tick
                elif (
                    active_incident is not None
                    and last_alert_tick is not None
                    and tick - last_alert_tick >= K
                ):
                    active_incident = None

                next_tick_at += interval
                delay = max(0.0, next_tick_at - loop.time())
                await asyncio.sleep(delay)

            self.status = "completed"
            await self.publish(
                {
                    "type": "scenario.stopped",
                    "run_id": self.run_id,
                    "reason": "scenario_complete",
                }
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status = "error"
            await self.publish(
                {"type": "scenario.error", "run_id": self.run_id, "message": str(exc)}
            )
            raise
