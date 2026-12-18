# Aussie Weather

A weather-bulletin web app for Australia: masthead, dateline, a plain-English
summary sentence, ruled timetable rows and a conditions ledger. Paper light /
warm dark, clean sans, one orange accent. Six tabs — Forecast, Radar,
Stations, Lightning, UV, Tides. Installable PWA, works offline with the last
fetched data.

This is a redesign of the original single-file Pixel-style app, with a data
upgrade built on one rule: **measured beats modelled, and every figure says
which it is.**

## Data sources & honesty table

| Figure | Source | Measured / forecast / modelled |
|---|---|---|
| Current temp, feels-like, wind, humidity, rain since 9 am | Nearest BOM station via relay (`data/relay.json`), if fresh (<2 h) and within 60 km | **Measured** |
| Current conditions (fallback) | ECMWF IFS via Open-Meteo | Modelled, labelled |
| Hourly + 7-day forecast, rain chance, range bars | ECMWF IFS (pinned `models=ecmwf_ifs`) via Open-Meteo | Model forecast |
| UV now | ARPANSA detector via relay, if fresh (<90 min) and within 150 km | **Measured** |
| UV now (fallback), peak, protection window, hourly curve | Open-Meteo UV | Modelled, labelled |
| Warnings | BOM official RSS feeds via relay; shown in BOM's words with issue time | Official |
| Air quality | Open-Meteo / CAMS European AQI | Modelled — **not** the Australian AQI, labelled as such |
| Tides, swell, water temp | Open-Meteo marine sea-level model | Modelled, labelled |
| Tides (optional key) | Stormglass harbour-station extremes | Official-station predictions |
| Radar | RainViewer observed composite tiles (past 2 hrs, animated) | Observed |
| Lightning | Blitzortung community network embed | Observed (community) |
| Yesterday, visibility | ECMWF IFS | Modelled, labelled |
| Moon | Computed from date | Computed |

Notes:

- The old app used BOM's undocumented `api.weather.bom.gov.au` app API, which
  began returning 403 in December 2026, plus a `corsproxy.io` fallback. Both
  are gone. Nothing here depends on them.
- BOM's ACCESS-G feed on Open-Meteo has been stale since 2025-06-26 and is
  deliberately not used. ECMWF IFS is pinned explicitly instead of
  Open-Meteo's opaque "best match" blend. ECMWF does not publish UV, so UV
  forecast figures come from Open-Meteo's UV variables and are labelled
  modelled.
- "No BOM warnings listed" is only ever shown when a warnings feed actually
  returned empty and the relay payload is fresh. Otherwise the app says
  warnings aren't loaded and links to BOM.

## The relay

BOM station observations (anonymous FTP), BOM warnings RSS and ARPANSA UV XML
can't be fetched from a browser (FTP / no CORS), so
`.github/workflows/update-data.yml` runs `scripts/update_data.py` about every
10 minutes (offset minutes `:04/:14/…`) and commits `data/relay.json`
same-origin. Each source is independent: on failure the previous payload is
kept, the error is recorded in `sources`, and the app staleness-checks
everything before calling it measured. The app works fully without the relay —
it just labels current conditions and UV as modelled.

After deploying, run the workflow once manually (Actions → *Update measured
weather data* → *Run workflow*) to populate `data/relay.json`, and confirm the
scheduled runs fire. GitHub sometimes delays first schedules on new repos.

## Deploy

GitHub Pages, deploy from branch `main`, root `/`. Upload the whole contents
of this folder, including `.github/workflows/update-data.yml` (the relay),
`data/relay.json`, `scripts/update_data.py`, icons, manifest and service
worker. No build step, no API keys required. The optional Stormglass key is
entered in the app's settings and stored only in the device's localStorage
(`au_weather_state_v4`, same key/format as the original app).

## Known limits

- Forecast is a model (ECMWF), not BOM's human-edited town forecast. BOM
  précis text via the FTP forecast products is a possible future relay
  addition; matching towns to arbitrary coordinates needs care.
- Measured current conditions need a BOM station within 60 km reporting
  within the last 2 hours; remote locations will usually show modelled
  figures, labelled.
- ARPANSA UV detectors are in major cities only; beyond 150 km the app shows
  modelled UV.
- Air quality is the modelled European AQI. An EPA Victoria key option was
  considered but not wired up — it needs per-state APIs and site matching.
- Modelled tide heights are relative to mean sea level, not a chart datum.
  Not for navigation.
- RainViewer free tiles cap at zoom 7 (the map zooms further, tiles upscale)
  and there are no forecast/nowcast frames on the free tier — frames shown
  are observed only and labelled with their time.
- Relay freshness depends on GitHub Actions scheduling, which can lag;
  staleness labelling covers this.
