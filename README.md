# Live Plane Tracker 🛩️

A Python app that shows the **aircraft flying over a country in real time**, on a live web map and in the terminal. Tunisia and Switzerland are built in.

It combines **four free live flight-tracking sources** (ADS-B networks of volunteer receivers) to get better coverage than any single one:

| Source | API |
|---|---|
| adsb.fi | `opendata.adsb.fi/api/v3` |
| adsb.lol | `api.adsb.lol/v2` |
| airplanes.live | `api.airplanes.live/v2` |
| OpenSky Network | `opensky-network.org/api/states/all` |

## Features

- **Merges the four sources** into one table of planes, removing duplicates and positions older than 60 seconds.
- **Keeps only the planes above the country**, using the country's outline (point-in-polygon test).
- **Respects each API's free limits**: adsb.lol allows 500 requests a day and OpenSky 400 credits a day, so each source has its own refresh interval and is paused automatically after a `429 Too Many Requests`.
- **A source that fails or is slow is skipped** for that round, so the others keep working.
- Shows the **flight number, airline, aircraft type, altitude, speed, heading and status**, with airline names and nearby airports from the included reference files (`airlines.csv`, `airports.csv`).
- **Two interfaces**: a live map in the browser (Leaflet), or a live table in the terminal (Rich).
- **Exports the latest data to `planes_live.csv`** on every refresh.

## Run it

```bash
pip install -r requirements.txt

# Web map (opens http://localhost:8000 in your browser)
python planes_web.py

# Or a live table in the terminal
python planes_live.py
```

It watches **Tunisia** by default. To change the country, set `COUNTRY = "Switzerland"` (or another country you add) at the top of `planes_live.py`. To add a country, give its map centre, zoom, search radius and outline in the `COUNTRIES` dictionary.

## Tech

Python · Requests · Pandas · Rich · REST APIs · HTML · CSS · JavaScript · Leaflet

---
Made by **Fares Ghazali**, Big Data student at EPI Sousse.
