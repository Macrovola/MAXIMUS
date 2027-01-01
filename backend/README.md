# Feed backend

Hourly pipeline that keeps the Geospatial Intelligence Tracker's map current.

| Step | Where | What |
|---|---|---|
| Fetch | GitHub Actions (`.github/workflows/fetch-feeds.yml`, minute 17 each hour) | `backend/fetch_feeds.py` pulls four public feeds and writes `data/feeds.json` |
| Store | `feeds-data` branch | One force-pushed commit holding the latest `data/feeds.json` (no history growth) |
| Deliver | Claude scheduled task | Copies the file into the published tracker site, which reads it on load |

## Sources
- USGS earthquakes M2.5+, past 7 days (GeoJSON)
- NASA EONET open natural events, past 30 days (JSON)
- NWS active U.S. weather alerts with polygons (GeoJSON; zone-only alerts are skipped)
- NASA FIRMS VIIRS active fires, past 24 h, high-confidence only, strongest 2,500 by fire radiative power (CSV)

If a source fails, its events from the previous run are kept and marked stale in `sources[]`. The job fails only if no data at all is available.

## Run locally
```
python -m unittest backend/test_fetch_feeds.py
python backend/fetch_feeds.py data/feeds.json
```
Run the workflow on demand from the Actions tab with **Run workflow**.

## Live media (added)
`backend/fetch_media.py` runs in the same hourly job and writes:

| File | Content | Refresh |
|---|---|---|
| `data/news.json` | GDELT 2.0 event records geolocated to a city, one point per source article, rolling 24 h (max 3,000) | hourly (last four 15-min files) |
| `data/wires.json` | Headlines (title, outlet, time, link only) from the RSS feeds in `media_sources.json`, tagged by region | hourly |
| `data/streams.json` | Live news channels and webcams from `media_sources.json`, each checked for reachability | hourly |
| `data/imagery.json` + `media/imagery/*.jpg` | NASA GIBS true-color image per region for the previous UTC day (NOAA-20 VIIRS, falling back to NOAA-21, Terra, Aqua) | daily |
| `data/manifest.json` | sha256 of every file, so the site sync publishes only what changed | hourly |

GDACS disaster alerts were also added to the hazard feeds in `data/feeds.json`.

To add or remove an outlet or stream, edit `backend/media_sources.json`. Region ids must match the site's regions.

## Mapping layers (added)
`backend/fetch_mapping.py` runs in the same hourly job. Each section refreshes only when older than its `refresh_days` in `backend/mapping_sources.json`, and keeps its previous output if a source fails.

| File | Content | Source | Refresh |
|---|---|---|---|
| `data/relief.json` + `media/relief/*.jpg` | Color shaded-relief image per region | NASA GIBS, ASTER GDEM v3 | 30 days |
| `data/night.json` + `media/night/*.jpg` | Night-lights image per region | NASA GIBS, VIIRS Black Marble composite | 30 days |
| `data/lidar.json` | Footprints of public lidar point-cloud collections (GeoJSON, simplified to 60 vertices and 12 parts each), with dataset links | OpenTopography catalog, incl. federated USGS 3DEP and NOAA | weekly |
| `data/infra.json` | IATA airports, military airfields, naval bases, seaports, nuclear and 1 GW+ power plants | OpenStreetMap via Overpass API (© OpenStreetMap contributors, ODbL) | weekly |

Limits: the relief and night images are basemaps at region scale; lidar's 1 m detail is not rendered, only where it exists. The night-lights composite shows typical lights, not the previous night, so it cannot show outages; daily VIIRS Day/Night Band layers can be listed in `night.daily_layers`, but their swaths leave large gaps. OpenStreetMap coverage of military and energy sites is uneven.
