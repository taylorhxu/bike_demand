# Data sources

A register of every source this project uses: what it is, its licence, how it is accessed, and the known
issues that affect modelling. Each source also has a machine-readable contract in `contracts/`.

## Register

| ID | Source | Access | Licence | Attribution | Contract |
|---|---|---|---|---|---|
| `oslo_trips` | Oslo City Bike historical trips, April 2019 → present | Monthly CSV/JSON from `data.urbansharing.com` | NLOD 2.0 | Oslo City Bike / UIP Bauer Media Outdoor Norge AS | `contracts/oslo_trips.yaml` |
| `oslo_trips_legacy` | Oslo City Bike trips, April 2016 → December 2018 (older format) | Monthly zipped CSV/JSON from `data-legacy.urbansharing.com`, plus station location and ID mapping files | NLOD 2.0 | As above | `contracts/oslo_trips_legacy.yaml` |
| `oslo_availability` | Oslo City Bike real-time station status (GBFS), archived by this repo | `gbfs.urbansharing.com`, `Client-Identifier` header required; snapshots every 5 min, bundled per run in weekly GitHub pre-releases | NLOD 2.0 | As above | planned |
| `oslo_stations` | Time-versioned station dimension derived from `oslo_trips` (not a download) | Built by `bikedemand.stations` | NLOD 2.0 | As above | `contracts/oslo_stations.yaml` |
| `oslo_legacy_station_crosswalk` | Legacy station ID → current station ID, derived from the legacy companion files and `oslo_stations` (not a download) | Built by `bikedemand.legacy_stations` | NLOD 2.0 | As above | `contracts/oslo_legacy_station_crosswalk.yaml` |
| `london_trips` | TfL Santander Cycles journeys, September 2015 → latest week | Weekly CSV files from `cycling.data.tfl.gov.uk` | TfL open data terms | "Powered by TfL Open Data" | planned |

Raw files are never committed. Only code, contracts, small test fixtures and derived summary outputs are.

## Oslo trips: what the data contains

From Oslo City Bike's own documentation:

- Trips of at least one minute, during regular opening hours (05:00–01:00). In practice a few shorter
  trips remain: see the first real-data check below.
- Cancelled trips and bikes moved by the operator's team (rebalancing) are **excluded**.
- Files are cut at midnight **UTC**, so daily totals will not match counts in local time.
- The current month's file is updated daily.

Fields: `started_at`, `ended_at`, `duration` (seconds), and for both start and end station: `id`, `name`,
`description`, `latitude`, `longitude`.

## First real-data check (September 2026)

Run on 18 October 2026 against the published September file:

| Measure | Value |
|---|---|
| Rows | 157,634 |
| Passed contract v1 | 157,542 |
| Quarantined | 92 (0.06%), all for duration under 60 s |
| Trips ending before they start | 0 |
| Duration not matching timestamps | 0 |

The 92 short trips (25–59 s) are genuine hops between neighbouring stations, such as Aker Brygge 3 →
Aker Brygge 2 and Vippetangen vest → øst, despite the documented one-minute minimum. Contract v2 keeps
them and marks them with `flag_short_trip`, so analyses can include or exclude them deliberately.

## Station dimension: first real-data run (April–September 2026)

Run in CI on 25 October 2026 (`Real-data check` workflow), building the station dimension from six
months of trips (916,680 rows ingested under contract v2; 1 row quarantined, in July, not yet
inspected):

| Measure | Value |
|---|---|
| Stations seen | 270 |
| Versions | 270 |
| Stations renamed or moved > 50 m | 0 |

No station changed name or moved in these six months. That is either a genuinely stable network over
one season, or a sign that the trip files carry each station's *current* attributes rather than the
attributes at trip time, in which case trips alone cannot recover the station history. This run
cannot tell the two apart. Next check: once this workflow is on `main`, run it manually over the full April 2019 → present
range (`workflow_dispatch` only works for workflows on the default branch), where some
renames and moves are almost certain; if that also finds none, use archived GBFS station information
and the legacy mapping files as the history source instead.

The first observed day is 31 March 2026: trips starting just after local midnight on 1 April fall on
31 March in UTC, as expected from the midnight-UTC file cut.

## Known issues and how they are handled

| Issue | Effect on modelling | Handling |
|---|---|---|
| UTC timestamps | Peaks shift by one or two hours depending on daylight saving | Convert to `Europe/Oslo` at ingestion; keep the UTC column too |
| Rebalancing excluded | We see demand, not how many bikes were at a station | Model demand only; use archived availability for supply-side questions |
| Opening hours | Zeros between 01:00 and 05:00 are structural, not low demand | Mask closed hours in training and evaluation |
| Legacy winter gaps | No January–March files in 2016 and 2017, no January–February in 2018 | Treat 2016–18 as a separate regime; core models use April 2019+ |
| COVID (2020–2021) | Behaviour shift (fewer commutes, more leisure) | Flag as a regime; test whether models trained before, during or after transfer |
| Station network changes | The graph's nodes change over time | Time-versioned station dimension (valid-from / valid-to). Built from April 2019+ trip data so far: per UTC day the most common name and coordinates are taken, and a rename or a move over 50 m starts a new version. Not yet built: legacy years and the GBFS cross-check. Checked against real 2026 months by the `Real-data check` workflow |
| Legacy station IDs | Different identifiers before 2019 | Use the operator's legacy-to-new mapping file; unmapped stations kept with a null new ID and flagged; legacy IDs mapping to several new IDs treated as unmapped. A separate crosswalk (`bikedemand.legacy_stations`) tries coordinate matches for unmapped stations; the first real run matched none, because unmapped stations have no usable location (see below) |
| Trips under 60 s | A handful per month despite the documented minimum | Kept and flagged (`flag_short_trip`), contract v2 |
| Archived availability gaps | 18–21 Oct 2026: GitHub ran the 15-minute schedule only ~6 times a day, leaving gaps of several hours | Archiver changed on 21 Oct 2026 to long-running 5-minute loops; treat earlier data as sparse |
| Station-hour sparsity | Most station-hours have zero or one trip, so naive models look good | Always report against seasonal-naive baselines, split by station activity level |

## Oslo legacy trips (2016–2018): what is and isn't documented

The publisher documents four variables per legacy trip: `start_station_id`, `start_time`, `end_station_id`,
`end_time`. There is no duration (it is derived) and no station name or coordinates on the trip; those
come from `legacy_station_locations.csv`, and current-system IDs from `legacy_new_station_id_mapping.csv`.

### First real-data check (September–October 2018)

Run in CI on 1 November 2026 (`Real-data check (Oslo legacy trips)` on PR #2). What the real files contain:

- **Trip headers** are `Start station,Start time,End station,End time`, not the snake_case names on the
  publisher's page. Each monthly zip holds one CSV, e.g. `trips-2018.10.1-2018.10.31.csv`.
- **Timestamps carry an explicit offset**, e.g. `2018-10-01 05:59:42 +0200`, in 2016 as in 2018. So
  the time zone is not a guess: offsets are used as given. Check: 0.002–0.004% of trips start
  01:00–05:00 Oslo time under this reading, against 2.3–2.5% if the wall-clock values were UTC. The
  first trips of the day start at about 06:00, consistent with the scheme opening at 06:00 then.
- **Mapping file** header is `new_id,legacy_id`: 308 legacy IDs, all one-to-one, none empty.
- **Locations file** has `legacy_id,latitude,longitude` (no names), 320 stations; at least one (292) has
  coordinates 0,0.

| Measure | 2018-09 | 2018-10 |
|---|---|---|
| Rows | 340,910 | 263,003 |
| Valid | 340,851 | 262,533 |
| Quarantined | 59 | 470 |
| Trips under 60 s (kept, flagged) | 12,451 (3.7%) | 8,698 (3.3%) |
| Trips touching a station with no mapping | 206,936 (61%) | 162,611 (62%) |
| Legacy stations seen | 238 | 245 |

Two findings to follow up, both open:

1. **The mapping covers far fewer stations than the trips use.** 117 legacy station IDs in these two
   months have no entry in the mapping, and they include the busiest ones (465, 292, 374, 405, ...). So
   the operator's mapping alone cannot link most 2018 trips to today's stations. Possible reasons, not
   yet tested: stations that closed before 2019, or late-legacy files already using another ID scheme.
   Next check: whether the unmapped IDs appear in the locations file, so they can be matched to current
   stations by coordinates.
2. **Short trips are far more common than after 2019** (3–4% against 0.06%). Early 2016 rows show
   same-station trips of 19–33 s, which look like re-docking rather than journeys. Not yet investigated;
   they stay flagged. The reason for the 470 quarantined October rows has not been looked at either.

### Legacy station crosswalk (20 December 2026): coordinates do not close the gap

To follow up finding 1, `bikedemand.legacy_stations` builds one row per legacy station:

1. The operator's mapping, where it has a new ID. Never overridden. Where the legacy location is known,
   the distance to the mapped current station is reported, as a check on the mapping and to calibrate
   the coordinate threshold.
2. Otherwise the nearest current station, if it is within 50 m **and** no second current station is
   within 50 m. Two close candidates (paired stations) are left unmatched rather than guessed.
3. Otherwise unmatched, with the reason: no usable location (missing, or outside the Oslo area such as
   0,0), ambiguous, or too far.

Current stations are taken at their earliest version in a station dimension built from April–June 2019
trips. Several legacy IDs may share one new ID; this is flagged, not rejected.

**First real run** (CI on PR #3, legacy months 2018-09 and 2018-10, reference months 2019-04 to 2019-06):

| Measure | Value |
|---|---|
| Legacy stations in the crosswalk | 432 |
| `operator` | 308 |
| `nearest` (coordinate match) | **0** |
| `unmatched_no_location` | 124 (all 117 unmapped stations seen in trips are among them) |
| Trip ends linked (operator) | 735,636 (61.0%) |
| Trip ends unlinked | 471,132 (39.0%) |
| Trips with both ends linked | 38.8%, with or without coordinate matching |
| Reference stations (2019-04 to 06) | 249 stations, 251 versions (2 moved > 50 m, none renamed) |

What this shows:

- **The locations file only locates stations the operator already mapped.** Every one of the 308 mapped
  IDs has a row, and the 12 extra rows have no usable coordinates. None of the 117 unmapped stations
  seen in trips has a usable location, so coordinate matching links nothing. This route is closed.
- **The locations file is not independent of the current system.** For the 248 mapped stations with
  usable coordinates, the distance to the mapped 2019 station is 0 m at the median, 0 m at p99 and 4 m at
  most. The file looks like it was written from current coordinates, not from where legacy stations
  stood. So it cannot calibrate the threshold, and it cannot show whether a station moved between 2018
  and 2019.
- 60 mapped stations also lack usable coordinates (308 mapped, 248 usable).
- The unmapped IDs come in runs (e.g. 337–352, 374–379, 402–405, 465–467), which may mean stations
  added late in the legacy era that never got a mapping entry. This is not tested.

The crosswalk code stays as a tidy single table of legacy → current IDs with reasons, but it adds no
coverage today. Other ways to recover the unmapped stations, none tried yet: match by origin–destination
patterns against 2019 stations, archived copies of the legacy station feed (e.g. the Wayback Machine),
or asking the operator.

## London trips: notes to confirm on ingestion

- Weekly files, with column names and formats that have changed over the years. Expect to write a
  per-era parser and a single normalised output schema.
- Check the date of the latest published file before relying on recent months.
- No coordinates in the trip files; join to the docking station feed.
