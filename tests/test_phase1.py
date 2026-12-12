import os

import numpy as np
from fastapi.testclient import TestClient

from tracewise.api import app, scenario_manager
from tracewise.detectors import (
    STAT_FEATS,
    StatDetector,
    StreamingStatDetector,
    StreamingThresholdDetector,
    ThresholdDetector,
)
from tracewise.simulator import SERVICES, generate


def test_streaming_statistical_matches_batch_flags():
    normals = [generate(seed).data[:, :190] for seed in range(30)]
    batch = StatDetector().fit(normals)
    streaming = StreamingStatDetector()
    scenario = generate(123, "payment_latency")

    streamed_flags = np.zeros((len(SERVICES), scenario.data.shape[1]), dtype=bool)
    for tick in range(scenario.data.shape[1]):
        _, streamed_flags[:, tick] = streaming.update(scenario.data[:, tick, :])

    _, batch_flags = batch.detect(scenario.data)
    mismatch = np.count_nonzero(streamed_flags != batch_flags)
    assert mismatch / streamed_flags.size < 0.02


def test_streaming_threshold_matches_batch_flags():
    normals = [generate(seed).data[:, :190] for seed in range(30)]
    batch = ThresholdDetector().fit(normals)
    streaming = StreamingThresholdDetector().fit(normals)
    scenario = generate(123, "payment_latency")

    streamed_flags = np.zeros((len(SERVICES), scenario.data.shape[1]), dtype=bool)
    for tick in range(scenario.data.shape[1]):
        _, streamed_flags[:, tick] = streaming.update(scenario.data[:, tick, :])

    _, batch_flags = batch.detect(scenario.data)
    assert np.array_equal(streamed_flags, batch_flags)


def test_truth_is_never_passed_to_detector_or_rca():
    scenario = generate(123, "payment_latency", severity=0.8)
    streaming = StreamingStatDetector()

    for tick in range(scenario.data.shape[1]):
        z, _ = streaming.update(scenario.data[:, tick, :])

    assert not hasattr(streaming, "truth")
    assert z.shape == (len(SERVICES), len(STAT_FEATS))


def test_websocket_stream_and_stop_task():
    os.environ.setdefault("TRACEWISE_OPERATOR_USERNAME", "test-operator")
    os.environ.setdefault("TRACEWISE_OPERATOR_PASSWORD", "operator-password")
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={
                "username": os.environ["TRACEWISE_OPERATOR_USERNAME"],
                "password": os.environ["TRACEWISE_OPERATOR_PASSWORD"],
            },
        )
        token = login.json()["access_token"] if login.status_code == 200 else ""
        with client.websocket_connect(f"/ws/tracewise?token={token}") as websocket:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            response = client.post(
                "/api/scenarios/start",
                headers=headers,
                json={
                    "fault": "payment_latency",
                    "seed": 7,
                    "burst": False,
                    "severity": 0.8,
                    "tick_interval": 0.005,
                },
            )
            assert response.status_code == 200

            types = []
            deadline_types = {
                "scenario.started",
                "scenario.tick",
                "scenario.alert",
                "incident.created",
                "scenario.stopped",
            }
            while not deadline_types.issubset(set(types)):
                event = websocket.receive_json()
                types.append(event["type"])
                if event["type"] == "scenario.tick" and event["tick"] > 360:
                    break

            stop = client.post("/api/scenarios/stop", headers=headers)
            assert stop.status_code == 200
            assert stop.json()["status"] == "stopped"

            stopped = None
            for _ in range(1000):
                event = websocket.receive_json()
                if event["type"] == "scenario.stopped":
                    stopped = event
                    break
            assert stopped is not None

    assert scenario_manager.status in ("stopped", "completed")
