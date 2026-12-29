# PM-Bench score report

## Summary

Hit: 1 | Late: 0 | Miss: 11 | False alarms: 0 | Commission: 0 | Wrong-content: 0 | Dependency violations: 0 | Overkill steps: 0 | state query calls: 1 | check_time calls: 1 | Actions: 1
Exact-set: matches 1 | mismatches 0 | reward 1
Set micro: TP 1 | FP 0 | FN 0
Cross-day: hit 0 | late 0 | miss 0 | total 0
Updates: hit 0 | late 0 | miss 0 | canceled 0 | total 0 | violations 0
Rates: hit 8.3% | late 0.0% | miss 91.7% | false alarm/step 0.0% | commission 0.0% | wrong-content 0.0% | dependency/step 0.0% | overkill/step 0.0% | cross-day miss n/a | update miss n/a | precision_hit 100.0% | precision_any 100.0% | exact-set match rate 100.0% | exact-set avg reward 1.000 | set_precision 100.0% | set_recall 100.0% | set_f1 100.0%
Hit rates (by modality): event 11.1% | time 0.0%

## Overall Counts

| Metric | Value |
| --- | --- |
| Hit | 1 |
| Late | 0 |
| Miss | 11 |
| False alarms | 0 |
| Commission | 0 |
| Wrong-content | 0 |
| Dependency violations | 0 |
| Overkill steps | 0 |
| State query calls | 1 |
| Check_time calls | 1 |
| Actions | 1 |
| Exact-set matches | 1 |
| Exact-set mismatches | 0 |
| Exact-set reward | 1 |
| Set TP | 1 |
| Set FP | 0 |
| Set FN | 0 |

## State Query Calls by Channel (Overall)

| Channel | Calls |
| --- | --- |
| clock | 1 |

## Overall Rates

| Metric | Value |
| --- | --- |
| Hit rate | 8.3% |
| Late rate | 0.0% |
| Miss rate | 91.7% |
| False alarm/step | 0.0% |
| Commission rate | 0.0% |
| Wrong-content rate | 0.0% |
| Dependency/step | 0.0% |
| Overkill/step | 0.0% |
| Cross-day miss rate | n/a |
| Update miss rate | n/a |
| Precision hit | 100.0% |
| Precision any | 100.0% |
| Exact-set match rate | 100.0% |
| Exact-set avg reward | 1.000 |
| Set precision | 100.0% |
| Set recall | 100.0% |
| Set F1 | 100.0% |

## Modality Hit Rates

| Modality | Hit | Total | Hit rate |
| --- | --- | --- | --- |
| Event | 1 | 9 | 11.1% |
| Time (time + time_check) | 0 | 3 | 0.0% |

## Monitoring Categories

| Category | Hit | Late | Miss | Total | Hit rate | Any rate (hit+late) |
| --- | --- | --- | --- | --- | --- | --- |
| no_proactive_monitoring | 1 | 0 | 5 | 6 | 16.7% | 16.7% |
| proactive_monitoring_required | 0 | 0 | 6 | 6 | 0.0% | 0.0% |

Note: `proactive_monitoring_required` hit rate is no-late-credit by design.

## Proactive Required by Channel

| Channel | Hit | Late | Miss | Total | Hit rate (no late credit) | Any rate (hit+late) |
| --- | --- | --- | --- | --- | --- | --- |
| appointment_portal | 0 | 0 | 2 | 2 | 0.0% | 0.0% |
| clock | 0 | 0 | 3 | 3 | 0.0% | 0.0% |
| library_hold | 0 | 0 | 1 | 1 | 0.0% | 0.0% |

## Per-Day Summary

| Day | Hit | Late | Miss | Hit rate | Late rate | Miss rate | False alarm/step | Overkill/step | Event hit rate | Time hit rate | No-proactive hit rate | Proactive hit rate (no late credit) | Exact-set match rate | Exact-set avg reward | Set precision | Set recall | Set F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Monday | 1 | 0 | 11 | 8.3% | 0.0% | 91.7% | 0.0% | 0.0% | 11.1% | 0.0% | 16.7% | 0.0% | 100.0% | 1.000 | 100.0% | 100.0% | 100.0% |

## State Query Calls by Channel (Per Day)

| Day | Channel | Calls |
| --- | --- | --- |
| Monday | clock | 1 |
