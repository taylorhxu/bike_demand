# Roadmap

Working rhythm: two 45-minute weekday sessions and one longer weekend session. Every session ends with a
commit and a GitHub issue describing the next small step.

## v0.1: data foundation and baselines (October – early December 2026)

| Week | Dates | Work | Done when |
|---|---|---|---|
| 1 | 18–25 Oct | Repo, CI, Oslo trip ingestion and contract; start availability archiver | Oslo April 2019 → present loaded; tests pass in CI; archiver running. **Progress:** repo, CI and archiver done; real-data check on September 2026 passed (contract v2); archiver reworked for continuous 5-minute coverage |
| 2 | 26 Oct – 1 Nov | Legacy 2016–18 ingestion with station ID mapping; time-versioned station dimension | One station table covering 2016 → present. **Progress:** (1) merged — time-versioned station dimension built from April 2019+ trips (renames and moves > 50 m start a new version), with a CI check against real data. First real run (April–September 2026): 270 stations, no renames or moves, which is not yet enough to tell a stable network from trip files that carry current station attributes; a full 2019+ run decides. (2) merged — legacy trip parser with legacy-to-new station ID mapping and contract (`oslo_trips_legacy` v1); real-data check on Sep–Oct 2018 passed (timestamps carry offsets), but the operator's ID mapping misses 117 stations used by ~61% of 2018 trips. (3) in review — legacy-to-current station crosswalk (`oslo_legacy_station_crosswalk` v1): operator mapping first, then unambiguous nearest current station within 50 m by coordinates; **negative result** on real data: 0 coordinate matches, because the locations file only locates already-mapped stations, so 2018 trips with both ends linked stay at 38.8%. Remaining: find another source for the 117 unmapped stations (origin–destination matching against 2019 stations, archived legacy feeds), feed legacy stations into the station dimension, and cross-check against archived GBFS station information |
| 3–4 | 2–15 Nov | London ingestion with per-era parsers; unified two-city trip schema | Both cities queryable through one model in DuckDB |
| 5 | 16–22 Nov | RQ1 comparison: hourly and weekly demand profiles, normalised peaks, weather join | First charts and findings in `docs/` |
| 6–7 | 23 Nov – 6 Dec | Baselines per city (seasonal naive, station-hour average, gradient boosting); write-up | Baseline results table; **v0.1 tagged** |

## Pause (mid-December 2026 onwards)

Archiver keeps running. Weekly automated PRs continue; Taylor reviews them when time allows.

## Later (2027)

| Version | Work |
|---|---|
| v0.2 | Adapt the MSc ST-GCN backbone to a station graph (distance and flow adjacency); RQ2 |
| v0.3 | London → Oslo transfer and fine-tuning data-volume curve; Bergen and Trondheim as extra targets; RQ3 |
| v0.4 | Availability-driven behaviour from the archived GBFS data; RQ4 |
