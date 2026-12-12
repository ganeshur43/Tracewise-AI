# TraceWise AI

Anomaly detection and root-cause ranking for a simulated 7-service e-commerce platform
(gateway, user, product, order, inventory, payment, database).

**All telemetry is synthetic**, produced by `tracewise/simulator.py` from a service call graph with
injected faults (7 types, random severity 0.15-1.0, with and without traffic bursts) and ground-truth labels.
Reported numbers describe this simulator, not production systems.

## Quick start
```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -q
python -m tracewise.benchmark            # writes results/benchmark.json + results/REPORT.md
uvicorn tracewise.api:app --port 8000    # dashboard: http://localhost:8000  API docs: /docs
# or: docker compose up --build
```
Optional Phase-0 compatibility: set `TRACEWISE_API_KEY` to require an `X-API-Key` header on mutating endpoints. The dashboard has an API-key field stored only in browser localStorage. JWT/RBAC is scheduled for the Phase 2 backend work.

## Layout
| file | role |
|---|---|
| `tracewise/simulator.py` | call-graph telemetry generator + fault injection + labels |
| `tracewise/detectors.py` | static threshold, rolling median/MAD, Isolation Forest (all debounced, k=3) |
| `tracewise/rca.py` | `R(s)=wa*A+wt*T+wd*D+we*E` ranking + baselines + evidence/next steps |
| `tracewise/benchmark.py` | disjoint train/val/test seeds; whole-scenario splits (no window leakage) |
| `tracewise/pipeline.py`, `api.py`, `static/index.html` | FastAPI service and dashboard |

## Method
Detectors flag per service; alerts within 10 s merge into one incident. RCA terms: **A** anomaly severity,
**T** onset ordering, **D** dependency (healthy callees, hurt callers), **E** service-local evidence
(trace self-time, own error spans, CPU, memory, pool, network). Weights are grid-searched on validation only.
Output is a ranked list of suspects with evidence; it is a heuristic, not a causal proof.

## Results (latest `results/REPORT.md`, 42 held-out fault scenarios + 20 fault-free)
See `results/REPORT.md`. Observations: fixed thresholds have the best precision but miss mild faults;
the statistical and IF detectors catch all faults but raise false alerts (traffic bursts are a main trigger).

## Known limitations
- Simulator, not real OpenTelemetry/Prometheus/Jaeger data; no Kafka, Postgres, Kubernetes, or LLM calls.
  Explanations are template-based from measured signals. Replacing the simulator with a collector
  adapter producing the same `(service, time, feature)` tensor is the main extension point.
- RCA's service-local evidence term (E) uses signals a real deployment must also export (self-time from spans, pool metrics).

## v2 implementation status

- React/TypeScript/Vite/Tailwind dashboard with dark/light themes, live WebSocket state and responsive pages.
- FastAPI streaming scenario manager, JWT viewer/operator roles, SQLite persistence and Alembic baseline migration.
- Synthetic telemetry only. The RCA output is explicitly heuristic and never presented as causal proof.
- Docker Desktop and `docker compose up` remain unverified in this environment because the Linux Docker engine could not start. Local `uvicorn` and `npm run build` verification are the current evidence.

## Dependency justification

- **Tailwind CSS:** utility-first responsive design with a small shared token surface.
- **Framer Motion:** accessible, reduced-motion-aware page and component transitions.
- **Recharts:** declarative streaming-compatible charts with bounded 1 Hz data history.
- **React Flow:** interactive dependency graph with animated edges and node highlighting.
- **Zustand:** small typed client store for WebSocket events and authentication state.

## Architecture

```mermaid
flowchart LR
  Browser[React dashboard] -->|JWT REST| API[FastAPI]
  Browser <-->|authenticated WebSocket| API
  API --> Manager[ScenarioManager]
  Manager --> Simulator[Synthetic simulator]
  Manager --> Detectors[Streaming detectors]
  Detectors --> RCA[Heuristic RCA]
  RCA --> DB[(SQLite / SQLAlchemy)]
  API --> DB
  API --> Benchmark[Benchmark JSON]
```

## Resume bullets supported by this build

- Built a synthetic-microservice observability MVP with a live React dashboard, WebSocket telemetry, persisted incidents and JWT role-based controls.
- Implemented streaming threshold/statistical anomaly detection, heuristic RCA evidence, and an evaluation benchmark covering 42 original held-out fault scenarios.

Do not add resume claims about Docker compose, Playwright, production causal accuracy or real telemetry until those environments are verified.

## 90-second demo

1. Set operator/viewer environment variables from `.env.example` and start the backend and frontend.
2. Sign in as the operator account.
3. Open Scenario Lab, choose `payment_latency`, seed `7`, severity `0.8`, optionally enable burst traffic, and start.
4. Observe live 1 Hz ticks, the injected ground-truth marker and the alert/detection delay.
5. Open Incidents, acknowledge the incident, reload, and verify the persisted status.
6. Open Analytics for the real `results/benchmark.json` numbers; note that these are simulator metrics, not production claims.
  Tuned weights put 0.9 on E, so dependency/temporal terms add little on this simulator.
- Incident state is in-memory; auth is a single optional API key (no RBAC).
- Single-fault scenarios only; no multi-root-cause incidents. Test set is small (42 faults), so differences of a few points are noise.
