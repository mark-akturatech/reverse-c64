## Runs

| run | recorder | evidence | frames | stop | script | phases |
|---|---|---|---:|---|---|---|
| machine-1 | machine | simulated | 6/6 | frames | file | title, play |
| vice-1 | vice | observed | 1/1 | frames | none | run |

- code bytes executed in a run: 74 of 86 (86.0%)
- observed (a VICE run: proof): 11 (12.8%)
- simulated only (the machine recorder: candidates): 63 (73.3%)
- phase `play`: 45 (52.3%)
- phase `run`: 11 (12.8%)
- phase `title`: 68 (79.1%)
- trace conflicts (`trace_conflict`): 0
- contradictions (`contradiction`): 0

Code no run reached: 12 bytes in 2 regions; the largest 2:

| start | end | size | where |
|---|---|---:|---|
| $084D | $0852 | 6 | `sub_0841[2]` |
| $0853 | $0858 | 6 | `sub_0841[3]` |

