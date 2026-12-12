import numpy as np

from tracewise.benchmark import groups
from tracewise.database import session_scope
from tracewise.detectors import (
    StatDetector,
    StreamingThresholdDetector,
    ThresholdDetector,
    debounce,
)
from tracewise.models import Incident
from tracewise.pipeline import run_scenario
from tracewise.simulator import IDX, SERVICES, F, generate, generate_cascade


def test_simulator_deterministic_and_labeled():
    a, b = generate(5, "payment_latency"), generate(5, "payment_latency")
    assert (
        np.array_equal(a.data, b.data)
        and a.root == "payment"
        and a.end - a.start == 120
    )
    assert generate(5).fault is None


def test_fault_propagates_upstream_with_lag():
    sc = generate(11, "payment_latency")
    mid = sc.start + 60
    base = sc.data[:, :150, F["p95"]].mean(axis=1)
    for s in ("payment", "order", "gateway"):
        assert sc.data[IDX[s], mid, F["p95"]] > 1.3 * base[IDX[s]]


def test_debounce_requires_k_consecutive():
    raw = np.array([[1, 1, 0, 1, 1, 1, 0]], bool)
    assert debounce(raw, 3).tolist() == [
        [False, False, False, False, False, True, False]
    ]


def test_groups_merge_gaps():
    f = np.zeros(100, bool)
    f[10:15] = f[20:25] = f[60] = True
    assert groups(f, 10) == [[10, 24], [60, 60]]


def test_normal_traffic_few_alerts():
    sc = generate(3)
    assert StatDetector().detect(sc.data)[1].any(axis=0).mean() < 0.05


def test_rca_finds_root_for_strong_fault():
    hits = 0
    for f in ("db_pool_exhaustion", "cpu_saturation", "service_unavailable"):
        out = run_scenario(f, seed=21)
        hits += (
            bool(out["incidents"])
            and out["incidents"][0]["suspects"][0]["service"] == out["truth"]["root"]
        )
    assert hits >= 2


def test_batch_streaming_threshold_parity():
    normals = [generate(s).data[:, :190] for s in range(30)]
    batch = ThresholdDetector().fit(normals)
    streaming = StreamingThresholdDetector().fit(normals)
    sc = generate(123, "payment_latency")
    streamed_flags = np.zeros((len(SERVICES), sc.data.shape[1]), dtype=bool)
    for t in range(sc.data.shape[1]):
        _, streamed_flags[:, t] = streaming.update(sc.data[:, t, :])
    _, batch_flags = batch.detect(sc.data)
    assert np.array_equal(streamed_flags, batch_flags)


def test_scenario_incident_ids_are_unique_and_truth_is_separate():
    a = run_scenario("payment_latency", seed=7)
    b = run_scenario("payment_latency", seed=7)
    if a["incidents"] and b["incidents"]:
        assert a["incidents"][0]["id"] != b["incidents"][0]["id"]
        assert a["scenario_run_id"] != b["scenario_run_id"]
        assert set(a["truth"]) == {"root", "start", "end", "burst"}
        assert "synthetic_truth" not in a


def test_incident_persists_in_sqlite():
    out = run_scenario("payment_latency", seed=987)
    if not out["incidents"]:
        return
    incident_id = out["incidents"][0]["id"]
    with session_scope() as db:
        row = db.query(Incident).filter(Incident.id == incident_id).first()
        assert row is not None
        row.status = "acknowledged"
    with session_scope() as db:
        row = db.query(Incident).filter(Incident.id == incident_id).first()
        assert row.status == "acknowledged"


def test_cascade_scenario_preserves_original_scenarios():
    original = generate(5, "payment_latency")
    cascade = generate_cascade(5, ["payment_latency", "db_pool_exhaustion"])
    assert original.root == "payment"
    assert cascade.root == "payment,database"
    assert cascade.start is not None and cascade.end is not None


def test_pipeline_rejects_unknown_fault():
    try:
        run_scenario("nope")
    except ValueError:
        return
    raise AssertionError
