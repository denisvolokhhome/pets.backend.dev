# Bundled data

## `us_zip_codes.csv.gz` — offline US ZIP code table

ZIP code → latitude, longitude, city, state for the 50 states, DC, Puerto Rico,
the U.S. Virgin Islands, Guam, American Samoa and the Northern Mariana Islands
(~41k rows). `app/services/zip_table.py` loads it into memory on first use and
`GeocodingService.geocode_zip` answers from it without any network call.

- **Source:** GeoNames postal code dumps, <https://download.geonames.org/export/zip/>
  (`US.zip`, `PR.zip`, `VI.zip`, `GU.zip`, `AS.zip`, `MP.zip`), downloaded 2026-12-22.
- **License:** [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/).
  Attribution: *Postal code data © GeoNames (www.geonames.org), CC BY 4.0.*
  Changes: reduced to the columns above, military APO/FPO/DPO codes (no state)
  dropped, territory state names normalised.
- **Coordinates** are GeoNames' ZIP centroids, which is the precision ZIP-based
  radius search needs.

Refresh (a few times a year is plenty; USPS adds ZIPs rarely):

```bash
for c in US PR VI GU AS MP; do
  curl -sSfLO https://download.geonames.org/export/zip/$c.zip && unzip -o $c.zip $c.txt
done
python scripts/build_us_zip_table.py US.txt PR.txt VI.txt GU.txt AS.txt MP.txt
```
