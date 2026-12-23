"""Offline US ZIP code table: ZIP -> coordinates, city and state.

Pure, network-free lookups over ``app/data/us_zip_codes.csv.gz`` (GeoNames
postal codes, CC BY 4.0; see ``app/data/README.md``). The file is parsed once,
on first use, and kept in memory (~41k rows, a few MB).
"""
from __future__ import annotations

import csv
import gzip
import io
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "us_zip_codes.csv.gz"

# "10001" or ZIP+4 "10001-1234"; only the first five digits are looked up.
_US_ZIP_RE = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*$")

_EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True, slots=True)
class ZipRecord:
    zip_code: str
    latitude: float
    longitude: float
    city: str
    state_code: str
    state: str


def normalize_us_zip(value: Optional[str]) -> Optional[str]:
    """Return the 5-digit ZIP for a US ZIP / ZIP+4 string, else None."""
    if not value:
        return None
    match = _US_ZIP_RE.match(value)
    return match.group(1) if match else None


class ZipTable:
    """In-memory ZIP index with exact lookup and nearest-centroid search."""

    def __init__(self, records: list[ZipRecord]):
        self._by_zip = {r.zip_code: r for r in records}
        # 1x1 degree grid buckets for nearest-ZIP search.
        self._grid: dict[tuple[int, int], list[ZipRecord]] = {}
        for r in records:
            self._grid.setdefault(_cell(r.latitude, r.longitude), []).append(r)

    def __len__(self) -> int:
        return len(self._by_zip)

    def lookup(self, zip_code: str) -> Optional[ZipRecord]:
        normalized = normalize_us_zip(zip_code)
        return self._by_zip.get(normalized) if normalized else None

    def nearest(
        self, latitude: float, longitude: float, max_distance_km: float
    ) -> Optional[ZipRecord]:
        """Closest ZIP centroid within ``max_distance_km``, or None.

        Searches the 3x3 block of grid cells around the point, which covers
        at least ~55 km in every direction anywhere in the US, so keep
        ``max_distance_km`` at or below that.
        """
        lat_cell, lon_cell = _cell(latitude, longitude)
        best: Optional[ZipRecord] = None
        best_km = max_distance_km
        for dlat in (-1, 0, 1):
            for dlon in (-1, 0, 1):
                for r in self._grid.get((lat_cell + dlat, lon_cell + dlon), ()):
                    km = haversine_km(latitude, longitude, r.latitude, r.longitude)
                    if km <= best_km:
                        best, best_km = r, km
        return best


def _cell(latitude: float, longitude: float) -> tuple[int, int]:
    return math.floor(latitude), math.floor(longitude)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def load_zip_table(path: Path = DATA_FILE) -> ZipTable:
    with gzip.open(path, "rb") as raw:
        reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8"))
        records = [
            ZipRecord(
                zip_code=row["zip"],
                latitude=float(row["latitude"]),
                longitude=float(row["longitude"]),
                city=row["city"],
                state_code=row["state_code"],
                state=row["state"],
            )
            for row in reader
        ]
    return ZipTable(records)


@lru_cache(maxsize=1)
def get_zip_table() -> ZipTable:
    """The process-wide table, loaded on first call."""
    return load_zip_table()
