"""Build app/data/us_zip_codes.csv.gz from the GeoNames postal code dumps.

Source: https://download.geonames.org/export/zip/ (GeoNames, CC BY 4.0).
See app/data/README.md for attribution and refresh instructions.

    for c in US PR VI GU AS MP; do
        curl -sSfLO https://download.geonames.org/export/zip/$c.zip && unzip -o $c.zip $c.txt
    done
    python scripts/build_us_zip_table.py US.txt PR.txt VI.txt GU.txt AS.txt MP.txt

The output is deterministic (sorted rows, gzip mtime 0), so rebuilding from the
same dumps produces a byte-identical file.
"""
import csv
import gzip
import io
import sys
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "app" / "data" / "us_zip_codes.csv.gz"
HEADER = ["zip", "latitude", "longitude", "city", "state_code", "state"]

# GeoNames ships the US territories as separate countries with inconsistent
# admin columns; use the USPS state code and name for them instead.
TERRITORIES = {
    "PR": "Puerto Rico",
    "VI": "U.S. Virgin Islands",
    "GU": "Guam",
    "AS": "American Samoa",
    "MP": "Northern Mariana Islands",
}


def build(sources: list[Path], output: Path = OUTPUT) -> int:
    rows: dict[str, list[str]] = {}
    for source in sources:
        with source.open(encoding="utf-8", newline="") as f:
            for line in f:
                # country, zip, place, state, state_code, county, county_code,
                # community, community_code, lat, lon, accuracy
                cols = line.rstrip("\n").split("\t")
                country, zip_code, city, lat, lon = cols[0], cols[1], cols[2], cols[9], cols[10]
                if country in TERRITORIES:
                    state_code, state = country, TERRITORIES[country]
                else:
                    state_code, state = cols[4], cols[3]
                if len(zip_code) != 5 or not zip_code.isdigit() or not lat or not lon:
                    continue
                # Military APO/FPO/DPO codes have no state and sit at overseas
                # bases; they are no use as a search centre, so leave them out.
                # (Two ZIPs appear both as a Hawaii place and as an FPO entry.)
                if not state_code:
                    continue
                rows.setdefault(zip_code, [zip_code, lat, lon, city, state_code, state])

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(HEADER)
    for zip_code in sorted(rows):
        writer.writerow(rows[zip_code])

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9
    ) as gz:
        gz.write(buf.getvalue().encode("utf-8"))
    return len(rows)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python scripts/build_us_zip_table.py US.txt [PR.txt ...]")
    count = build([Path(p) for p in sys.argv[1:]])
    print(f"wrote {count} ZIP codes to {OUTPUT}")
