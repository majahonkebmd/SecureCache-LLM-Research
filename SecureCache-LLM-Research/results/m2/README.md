# M2 validated summary results

The student ran the real A/B experiments on the WSL GPU using implementation commit `bcf40bd19654e6725870292e5776ace37750438d`. The separate validator reported PASS for both sessions.

- [Pilot summary](pilot_summary.csv): 2 runs, 12 measured requests, all successful.
- [Baseline summary](baseline_summary.csv): 24 runs, 720 measured requests, all successful.
- [Completion report](../../docs/m2-completion-report.md): methodology, results and limitations.

These files are exported summaries, not raw request logs or full Prometheus snapshots. Keep a local backup of `results/raw/m2-pilot/` and `results/raw/m2-baseline/` (or the actual original output locations). Raw evidence is needed for further request-level analysis and reproduction. Do not mix the pilot into the baseline aggregation.
