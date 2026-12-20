"""Legacy (2016-18) to current station crosswalk: operator mapping first, then coordinate matching.

The operator's `legacy_new_station_id_mapping.csv` links only some legacy stations to current IDs. The
first real-data check (Sep-Oct 2018) found 117 legacy stations used in trips with no mapping entry,
touching ~61% of trips. This module builds one crosswalk row per legacy station, choosing the new ID
in this order:

1. **operator**: the operator's mapping, when it gives a new ID. It is never overridden. Where the legacy
   location is known, the distance to the mapped station is recorded (`operator_distance_m`), which both
   cross-checks the mapping. (First real run, Dec 2026: 0-4 m for all mapped stations, so the locations
   file appears to carry current coordinates and cannot calibrate the threshold.)
2. **nearest**: otherwise, the nearest current station, accepted only if it is within `threshold_m` and
   *no other* current station is also within `threshold_m`. A match is never guessed between two close
   candidates (paired stations such as "Aker Brygge 2" and "3" sit a few tens of metres apart).

Everything else stays unmatched, with the reason in `match_method`:
`unmatched_no_location` (no row in the locations file, or coordinates outside the Oslo area, e.g. 0,0),
`unmatched_ambiguous` (two or more candidates within the threshold), `unmatched_too_far`.

Several legacy IDs may end up with the same new ID (`flag_shared_new_id`). That is allowed, not
rejected: if late-legacy files used a second ID scheme for the same physical stations, sharing is
exactly what a correct crosswalk looks like. It is flagged so the real-data report can show how common
it is.

First real run (Sep-Oct 2018, see docs/data-sources.md): 0 coordinate matches. The locations file
has no usable coordinates for any unmapped station, so this step currently adds no coverage.

Current stations come from the station dimension (`bikedemand.stations`); each station's *earliest*
version is used, being closest in time to the legacy years. Build the dimension from the earliest
current-format months (from 2019-04) for this.

Usage:
    python -m bikedemand.legacy_stations [--legacy-start 2018-09 --legacy-end 2018-10] [--summary report.md]

Reads data/clean/oslo_stations/stations.parquet, the raw legacy mapping and locations files in
data/raw/oslo_trips_legacy/ (downloaded by bikedemand.ingest.oslo_trips_legacy), and, for the coverage
report, cleaned legacy trips. Writes data/clean/oslo_legacy_stations/crosswalk.parquet.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import polars as pl

from bikedemand import DATA_DIR
from bikedemand.contracts import Contract
from bikedemand.ingest.oslo_trips_legacy import load_station_locations, load_station_mapping, months
from bikedemand.stations import haversine_m

log = logging.getLogger(__name__)

MATCH_THRESHOLD_M = 50.0
# Same bounds as the oslo_stations contract: anything outside (e.g. 0,0) is not a usable location.
OSLO_LAT = (59.0, 60.5)
OSLO_LON = (10.0, 11.5)

METHODS = ("operator", "nearest", "unmatched_no_location", "unmatched_ambiguous", "unmatched_too_far")


def reference_stations(dim: pl.DataFrame) -> pl.DataFrame:
    """One row per current station: coordinates of its earliest version (closest to the legacy years)."""
    return (
        dim.sort("station_id", "version")
        .group_by("station_id", maintain_order=True)
        .first()
        .select("station_id", "name", "latitude", "longitude", "first_seen")
    )


def _in_oslo(lat: pl.Expr, lon: pl.Expr) -> pl.Expr:
    return lat.is_between(*OSLO_LAT) & lon.is_between(*OSLO_LON)


def nearest_two(locations: pl.DataFrame, reference: pl.DataFrame) -> pl.DataFrame:
    """For each legacy station with a usable location: nearest and second-nearest current station."""
    usable = locations.filter(_in_oslo(pl.col("latitude"), pl.col("longitude")))
    pairs = (
        usable.select("legacy_id", lat="latitude", lon="longitude")
        .join(reference.select("station_id", "latitude", "longitude"), how="cross")
        .with_columns(d=haversine_m(pl.col("lat"), pl.col("lon"), pl.col("latitude"), pl.col("longitude")))
        .sort("legacy_id", "d", "station_id")
    )
    return pairs.group_by("legacy_id", maintain_order=True).agg(
        nearest_id=pl.col("station_id").first(),
        distance_m=pl.col("d").first(),
        second_nearest_m=pl.col("d").get(1, null_on_oob=True),
    )


def build_crosswalk(
    locations: pl.DataFrame,
    mapping: pl.DataFrame,
    reference: pl.DataFrame,
    seen_ids: list[str] | None = None,
    threshold_m: float = MATCH_THRESHOLD_M,
) -> pl.DataFrame:
    """One row per legacy station (in the locations file, the mapping, or `seen_ids` from trips)."""
    ids = pl.concat(
        [
            locations.select("legacy_id"),
            mapping.select("legacy_id"),
            pl.DataFrame({"legacy_id": seen_ids or []}, schema={"legacy_id": pl.String}),
        ]
    ).unique()
    usable_loc = locations.with_columns(
        usable=_in_oslo(pl.col("latitude"), pl.col("longitude")).fill_null(False)
    ).select("legacy_id", legacy_latitude="latitude", legacy_longitude="longitude", usable="usable")
    ref_coords = reference.select("station_id", ref_lat="latitude", ref_lon="longitude")

    cw = (
        ids.join(usable_loc, on="legacy_id", how="left")
        .join(mapping.select("legacy_id", operator_id="new_id"), on="legacy_id", how="left")
        .join(nearest_two(locations, reference), on="legacy_id", how="left")
        .join(ref_coords, left_on="operator_id", right_on="station_id", how="left")
        .with_columns(usable=pl.col("usable").fill_null(False))
    )
    within = pl.col("distance_m") <= threshold_m
    second_within = pl.col("second_nearest_m").is_not_null() & (pl.col("second_nearest_m") <= threshold_m)
    method = (
        pl.when(pl.col("operator_id").is_not_null())
        .then(pl.lit("operator"))
        .when(~pl.col("usable"))
        .then(pl.lit("unmatched_no_location"))
        .when(within & ~second_within)
        .then(pl.lit("nearest"))
        .when(within)
        .then(pl.lit("unmatched_ambiguous"))
        .otherwise(pl.lit("unmatched_too_far"))
    )
    cw = cw.with_columns(match_method=method).with_columns(
        new_id=pl.when(pl.col("match_method") == "operator")
        .then(pl.col("operator_id"))
        .when(pl.col("match_method") == "nearest")
        .then(pl.col("nearest_id"))
        .otherwise(None),
        operator_distance_m=pl.when(pl.col("usable"))
        .then(
            haversine_m(
                pl.col("legacy_latitude"), pl.col("legacy_longitude"), pl.col("ref_lat"), pl.col("ref_lon")
            )
        )
        .otherwise(None),
        # Distances describe the nearest candidate; meaningless without a usable location.
        distance_m=pl.when(pl.col("usable")).then(pl.col("distance_m")).otherwise(None),
        second_nearest_m=pl.when(pl.col("usable")).then(pl.col("second_nearest_m")).otherwise(None),
    )
    shared = pl.col("new_id").is_not_null() & (pl.col("legacy_id").count().over("new_id") > 1)
    return (
        cw.with_columns(flag_shared_new_id=shared.fill_null(False))
        .select(
            "legacy_id",
            "legacy_latitude",
            "legacy_longitude",
            "new_id",
            "match_method",
            "distance_m",
            "second_nearest_m",
            "operator_distance_m",
            "flag_shared_new_id",
        )
        .sort("legacy_id")
    )


def trip_end_coverage(trips: pl.DataFrame, crosswalk: pl.DataFrame) -> pl.DataFrame:
    """Trip ends (start or end) by match method, for cleaned legacy trips."""
    ends = pl.concat([trips.select(legacy_id=pl.col(f"{s}_station_legacy_id")) for s in ("start", "end")])
    return (
        ends.join(crosswalk.select("legacy_id", "match_method"), on="legacy_id", how="left")
        .with_columns(pl.col("match_method").fill_null("not_in_crosswalk"))
        .group_by("match_method")
        .agg(trip_ends=pl.len())
        .with_columns(share=(pl.col("trip_ends") / pl.col("trip_ends").sum()).round(4))
        .sort("trip_ends", descending=True)
    )


def linked_trip_shares(trips: pl.DataFrame, crosswalk: pl.DataFrame) -> dict[str, float]:
    """Share of trips with both ends linked: operator mapping alone vs operator plus coordinates."""
    methods = crosswalk.select("legacy_id", "match_method")
    t = trips.select("start_station_legacy_id", "end_station_legacy_id")
    for side in ("start", "end"):
        t = t.join(
            methods.rename({"legacy_id": f"{side}_station_legacy_id", "match_method": side}),
            on=f"{side}_station_legacy_id",
            how="left",
        )

    def share(ok: list[str]) -> float:
        both = pl.col("start").is_in(ok).fill_null(False) & pl.col("end").is_in(ok).fill_null(False)
        return round(float(t.select(both.sum()).item()) / max(t.height, 1), 4)

    return {"operator_only": share(["operator"]), "operator_plus_nearest": share(["operator", "nearest"])}


def summary_markdown(
    crosswalk: pl.DataFrame,
    threshold_m: float,
    coverage: pl.DataFrame | None = None,
    linked: dict[str, float] | None = None,
) -> str:
    lines = ["## Legacy station crosswalk", "", f"Coordinate threshold: {threshold_m:g} m", ""]
    counts = crosswalk["match_method"].value_counts().sort("count", descending=True)
    lines += ["| match_method | legacy stations |", "|---|---|"]
    lines += [f"| {m} | {n} |" for m, n in counts.iter_rows()]
    lines.append(f"| shared new ID (any method) | {int(crosswalk['flag_shared_new_id'].sum())} |")

    op = crosswalk.filter(pl.col("operator_distance_m").is_not_null())["operator_distance_m"]
    lines += ["", "### Operator mapping cross-check (legacy location vs mapped current station)", ""]
    if op.len():
        q = {p: op.quantile(p, "nearest") for p in (0.5, 0.9, 0.99)}
        lines.append(
            f"- {op.len()} mapped stations with a usable location; distance median {q[0.5]:.0f} m, "
            f"p90 {q[0.9]:.0f} m, p99 {q[0.99]:.0f} m, max {op.max():.0f} m; "
            f"over threshold: {int((op > threshold_m).sum())}"
        )
    else:
        lines.append("- No mapped station has both a usable legacy location and a current station.")
    near = crosswalk.filter(pl.col("match_method") == "nearest")["distance_m"]
    if near.len():
        lines.append(f"- Coordinate matches: {near.len()}, distance median {near.median():.0f} m")
    if coverage is not None:
        lines += ["", "### Trip ends by match method", "", "| match_method | trip ends | share |"]
        lines += ["|---|---|---|"] + [f"| {m} | {n} | {s} |" for m, n, s in coverage.iter_rows()]
    if linked is not None:
        lines += [
            "",
            f"Trips with both ends linked: operator mapping only {linked['operator_only']:.1%}, "
            f"with coordinate matches {linked['operator_plus_nearest']:.1%}.",
        ]
    unmatched = crosswalk.filter(pl.col("match_method").str.starts_with("unmatched"))
    if coverage is not None and unmatched.height:
        lines += ["", f"Unmatched legacy IDs (first 30): {sorted(unmatched['legacy_id'].to_list())[:30]}"]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--legacy-start", help="First cleaned legacy month for the coverage report, YYYY-MM")
    parser.add_argument("--legacy-end", help="Last cleaned legacy month for the coverage report, YYYY-MM")
    parser.add_argument("--threshold-m", type=float, default=MATCH_THRESHOLD_M)
    parser.add_argument("--summary", type=Path, help="Append a Markdown report to this file")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    raw = DATA_DIR / "raw" / "oslo_trips_legacy"
    mapping, _ = load_station_mapping((raw / "legacy_new_station_id_mapping.csv").read_bytes())
    locations = load_station_locations((raw / "legacy_station_locations.csv").read_bytes())
    dim = pl.read_parquet(DATA_DIR / "clean" / "oslo_stations" / "stations.parquet")

    trips = None
    if args.legacy_start and args.legacy_end:
        root = DATA_DIR / "clean" / "oslo_trips_legacy"
        paths = [
            root / f"year={y}" / f"month={m:02d}" / "trips.parquet"
            for y, m in months(args.legacy_start, args.legacy_end)
        ]
        trips = pl.read_parquet(paths, columns=["start_station_legacy_id", "end_station_legacy_id"])
    seen = (
        pl.concat([trips["start_station_legacy_id"], trips["end_station_legacy_id"]]).unique().to_list()
        if trips is not None
        else None
    )

    crosswalk = build_crosswalk(locations, mapping, reference_stations(dim), seen, args.threshold_m)
    Contract.load("oslo_legacy_station_crosswalk").enforce(crosswalk)
    out = DATA_DIR / "clean" / "oslo_legacy_stations" / "crosswalk.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    crosswalk.write_parquet(out)

    coverage = trip_end_coverage(trips, crosswalk) if trips is not None else None
    linked = linked_trip_shares(trips, crosswalk) if trips is not None else None
    summary = summary_markdown(crosswalk, args.threshold_m, coverage, linked)
    log.info(summary)
    if args.summary:
        with args.summary.open("a") as f:
            f.write(summary)


if __name__ == "__main__":
    main()
