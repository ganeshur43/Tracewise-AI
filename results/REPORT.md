# TraceWise AI benchmark report

_Synthetic telemetry from tracewise.simulator. Numbers describe the simulator, not production._

Split sizes (scenarios): {'train': 25, 'val': 31, 'test': 62}; test fault scenarios: 42; RCA evaluated on 42 detected faults.

## Detection (test set)

| detector | precision | recall | F1 | FPR (tick) | mean delay s | median delay s |
|---|---|---|---|---|---|---|
| threshold | 1.0 | 0.929 | 0.963 | 0.0 | 4.5 | 4.0 |
| statistical | 0.741 | 1.0 | 0.851 | 0.0356 | 2.1 | 2.0 |
| isolation_forest | 0.795 | 1.0 | 0.886 | 0.05 | 6.3 | 2.0 |

## Root-cause ranking (weights tuned on validation: {'wa': 0.0, 'wt': 0.0, 'wd': 0.1, 'we': 0.9})

| method | top-1 | top-3 |
|---|---|---|
| earliest_onset | 0.857 | 0.952 |
| highest_severity | 0.833 | 1.0 |
| dependency_aware_default_weights | 0.905 | 0.976 |
| dependency_aware_tuned | 0.952 | 1.0 |

## Per-fault (tuned ranking)

| fault | n | top-1 | top-3 |
|---|---|---|---|
| payment_latency | 6 | 1.00 | 1.00 |
| db_pool_exhaustion | 6 | 1.00 | 1.00 |
| cpu_saturation | 6 | 1.00 | 1.00 |
| memory_pressure | 6 | 1.00 | 1.00 |
| http_500 | 6 | 1.00 | 1.00 |
| network_delay | 6 | 0.67 | 1.00 |
| service_unavailable | 6 | 1.00 | 1.00 |

## Performance (this machine, single process)

- statistical detector: 45,847 metric samples/s
- isolation forest scoring: 147,166 metric samples/s
- RCA ranking latency: 0.873 ms mean
- total benchmark runtime: 221.2 s
