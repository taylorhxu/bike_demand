"""Legacy station crosswalk tests on a small synthetic network.

Current stations (from a station dimension):
- 600 moved about 300 m north in a later version; the earliest version is the reference.
- 610 stands alone.
- 620 and 621 are a pair about 30 m apart.
- 630 stands alone.

Legacy stations:
- 1: operator maps to 600; located 10 m from 600's earliest position.
- 2: unmapped, 10 m from 610 -> nearest.
- 3: unmapped, ~15 m from both 620 and 621 -> ambiguous.
- 4: unmapped, over 1 km from anything -> too far.
- 5: unmapped, at 0,0 -> no location.
- 6: unmapped, 2 m from 600's *later* position but ~300 m from its earliest -> too far.
- 7: unmapped, 4 m from 630 -> nearest; shares 630 with 8.
- 8: operator maps to 630; no location row.
- 9: in the mapping with an empty new ID, 5 m from 610 -> falls back to coordinates; shares 610 with 2.
- 10: operator maps to 610 but sits next to 630 -> operator kept, large operator_distance_m.
- 99: seen only in trips -> no location.
"""

from datetime import date

import polars as pl
import pytest

from bikedemand.contracts import Contract
from bikedemand.ingest.oslo_trips_legacy import load_station_locations, load_station_mapping
from bikedemand.legacy_stations import (
    METHODS,
    build_crosswalk,
    linked_trip_shares,
    reference_stations,
    summary_markdown,
    trip_end_coverage,
)

DIM = pl.DataFrame(
    {
        "station_id": ["600", "600", "610", "620", "621", "630"],
        "version": [1, 2, 1, 1, 1, 1],
        "name": ["A", "A", "B", "C2", "C3", "D"],
        "latitude": [59.9100, 59.9127, 59.9200, 59.9300, 59.93027, 59.9400],
        "longitude": [10.75, 10.75, 10.76, 10.77, 10.77, 10.78],
        "first_seen": [date(2019, 4, 1), date(2021, 5, 1)] + [date(2019, 4, 1)] * 4,
    }
)
LOCATIONS_CSV = b"""legacy_id,latitude,longitude
1,59.91009,10.75
2,59.92009,10.76
3,59.930135,10.77
4,59.9500,10.79
5,0,0
6,59.91272,10.75
7,59.94004,10.78
9,59.92,10.76009
10,59.94001,10.78
"""
MAPPING_CSV = b"legacy_id,new_id\n1,600\n8,630\n9,\n10,610\n"


@pytest.fixture
def crosswalk() -> pl.DataFrame:
    locations = load_station_locations(LOCATIONS_CSV)
    mapping, _ = load_station_mapping(MAPPING_CSV)
    return build_crosswalk(locations, mapping, reference_stations(DIM), seen_ids=["1", "99"])


def _row(cw: pl.DataFrame, legacy_id: str) -> dict:
    return cw.filter(pl.col("legacy_id") == legacy_id).row(0, named=True)


def test_reference_uses_earliest_version():
    ref = reference_stations(DIM)
    assert ref.height == 5
    assert ref.filter(pl.col("station_id") == "600")["latitude"].item() == 59.9100


@pytest.mark.parametrize(
    ("legacy_id", "method", "new_id"),
    [
        ("1", "operator", "600"),
        ("2", "nearest", "610"),
        ("3", "unmatched_ambiguous", None),
        ("4", "unmatched_too_far", None),
        ("5", "unmatched_no_location", None),
        ("6", "unmatched_too_far", None),
        ("7", "nearest", "630"),
        ("8", "operator", "630"),
        ("9", "nearest", "610"),
        ("10", "operator", "610"),
        ("99", "unmatched_no_location", None),
    ],
)
def test_match_methods(crosswalk, legacy_id, method, new_id):
    row = _row(crosswalk, legacy_id)
    assert row["match_method"] == method
    assert row["new_id"] == new_id


def test_one_row_per_legacy_id_and_known_methods(crosswalk):
    assert crosswalk.height == 11
    assert crosswalk["legacy_id"].is_unique().all()
    assert set(crosswalk["match_method"]) <= set(METHODS)


def test_distances(crosswalk):
    assert _row(crosswalk, "2")["distance_m"] == pytest.approx(10, abs=1)
    assert _row(crosswalk, "1")["operator_distance_m"] == pytest.approx(10, abs=1)
    # Operator mapping is kept even when the legacy location is far from the mapped station.
    assert _row(crosswalk, "10")["operator_distance_m"] > 2000
    # No usable location: no distances.
    assert _row(crosswalk, "5")["distance_m"] is None
    assert _row(crosswalk, "5")["operator_distance_m"] is None
    assert _row(crosswalk, "8")["operator_distance_m"] is None


def test_shared_new_ids_are_flagged_not_rejected(crosswalk):
    shared = set(crosswalk.filter(pl.col("flag_shared_new_id"))["legacy_id"])
    assert shared == {"2", "7", "8", "9", "10"}  # 610: 2, 9, 10; 630: 7, 8


def test_threshold_is_configurable():
    locations = load_station_locations(LOCATIONS_CSV)
    mapping, _ = load_station_mapping(MAPPING_CSV)
    cw = build_crosswalk(locations, mapping, reference_stations(DIM), threshold_m=8)
    assert _row(cw, "2")["match_method"] == "unmatched_too_far"  # 10 m away
    assert _row(cw, "9")["match_method"] == "nearest"  # 5 m away
    assert _row(cw, "3")["match_method"] == "unmatched_too_far"  # ~15 m from both of the pair


def test_crosswalk_satisfies_contract(crosswalk):
    assert Contract.load("oslo_legacy_station_crosswalk").validate(crosswalk) == []


def test_coverage_and_linked_shares(crosswalk):
    trips = pl.DataFrame(
        {
            "start_station_legacy_id": ["1", "2", "3", "99"],
            "end_station_legacy_id": ["2", "1", "1", "1"],
        }
    )
    cov = dict(trip_end_coverage(trips, crosswalk).select("match_method", "trip_ends").iter_rows())
    assert cov == {"operator": 4, "nearest": 2, "unmatched_ambiguous": 1, "unmatched_no_location": 1}
    linked = linked_trip_shares(trips, crosswalk)
    assert linked == {"operator_only": 0.0, "operator_plus_nearest": 0.5}

    md = summary_markdown(crosswalk, 50, trip_end_coverage(trips, crosswalk), linked)
    assert "| nearest | 3 |" in md
    assert "operator mapping only 0.0%, with coordinate matches 50.0%" in md
