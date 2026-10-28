import csv
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests
import pandas as pd
from rich.console import Console
from rich.live import Live
from rich.table import Table

# Settings
COUNTRY = "Tunisia"          # which country to watch (see COUNTRIES below)
REFRESH_SECONDS = 3          # new data + screen update every 3 seconds
TIMEOUT_SECONDS = 2.5        # a source slower than this is skipped for this round
MAX_POSITION_AGE = 60        # ignore positions older than this (seconds)

# Each country: map centre (latitude, longitude), map zoom, search radius in nautical miles (250 = maximum)
# and its outline (longitude, latitude), used to keep only the planes above it
COUNTRIES = {
    "Switzerland": {
        "center": (46.8, 8.2), "zoom": 8, "radius_nm": 130,
        "outline": [
            (9.59, 47.53), (9.63, 47.35), (9.48, 47.10), (9.93, 46.92), (10.44, 46.89), (10.36, 46.48),
            (9.92, 46.31), (9.18, 46.44), (9.04, 45.83), (8.83, 45.98), (8.49, 46.01), (8.32, 46.16),
            (7.76, 45.82), (7.27, 45.78), (6.84, 45.99), (6.80, 46.39), (6.60, 46.45), (6.40, 46.40),
            (6.24, 46.30), (6.10, 46.14),
            (5.96, 46.14), (6.02, 46.27), (6.04, 46.73), (6.70, 47.06), (6.98, 47.28), (6.88, 47.37),
            (7.00, 47.50), (7.13, 47.50), (7.19, 47.45),
            (7.47, 47.62), (8.32, 47.61), (8.52, 47.83),
        ],
    },
    # Outline of Tunisia plus a strip of its coastal sea; Sicily, Malta and Libya stay outside
    "Tunisia": {
        "center": (34.0, 9.6), "zoom": 7, "radius_nm": 250,
        "outline": [
            (8.62, 37.15), (9.60, 37.50), (10.30, 37.40), (11.20, 37.20), (11.30, 36.70), (11.00, 36.00),
            (11.40, 35.60), (11.60, 35.00), (11.75, 34.60), (11.30, 34.10), (11.40, 33.60), (11.60, 33.15),
            (11.45, 32.60), (10.90, 32.00), (10.30, 31.70), (10.00, 30.90), (9.50, 30.23), (9.05, 31.90),
            (8.00, 32.60), (7.60, 33.20), (7.52, 33.90), (8.25, 34.65), (8.30, 35.30), (8.30, 36.20),
            (8.45, 36.70), (8.62, 36.94),
        ],
    },
}
OUTLINE = COUNTRIES[COUNTRY]["outline"]
# Box around the outline (used to ask OpenSky)
AREA = {"lat": (min(y for _, y in OUTLINE), max(y for _, y in OUTLINE)),
        "lon": (min(x for x, _ in OUTLINE), max(x for x, _ in OUTLINE))}

# 1. API URLs (four free networks of volunteer receivers, combined for better coverage)
lat, lon = COUNTRIES[COUNTRY]["center"]
RADIUS_NM = COUNTRIES[COUNTRY]["radius_nm"]
sources = {
    "adsb.fi": f"https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{RADIUS_NM}",
    "adsb.lol": f"https://api.adsb.lol/v2/point/{lat}/{lon}/{RADIUS_NM}",
    "airplanes.live": f"https://api.airplanes.live/v2/point/{lat}/{lon}/{RADIUS_NM}",
    "OpenSky": "https://opensky-network.org/api/states/all?lamin={}&lomin={}&lamax={}&lomax={}".format(
        AREA["lat"][0], AREA["lon"][0], AREA["lat"][1], AREA["lon"][1]),
}
# Seconds between two requests to each source, to stay under their free limits:
# adsb.lol allows 500 requests per day; OpenSky gives 400 credits per day without an account,
# and a request costs 1 credit for a box up to 25 square degrees, 2 up to 100, 3 up to 400
box = (AREA["lat"][1] - AREA["lat"][0]) * (AREA["lon"][1] - AREA["lon"][0])
opensky_credits = 1 if box <= 25 else 2 if box <= 100 else 3
MIN_INTERVAL = {"adsb.fi": REFRESH_SECONDS, "adsb.lol": 180, "airplanes.live": REFRESH_SECONDS,
                "OpenSky": 86400 * opensky_credits // 400 + 30}

# 2. HTTP request headers
headers = {
    "User-Agent": "Mozilla/5.0"
}
session = requests.Session()     # reuses connections, so each request is faster
session.headers.update(headers)
pool = ThreadPoolExecutor(max_workers=len(sources))


last_result = {}      # source -> (aircraft, server time) of its last good answer
next_allowed = {}     # source -> time when we may ask it again
paused_reason = {}    # source -> why it is paused (rate limit, blocked...)


def fetch(source_url):
    response = session.get(source_url, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    # 3. Parse the JSON
    body = response.json()
    if "states" in body:
        return from_opensky(body)
    # "now" = server time of the snapshot (milliseconds); fall back to our own clock
    now = body.get("now") or time.time()
    return body.get("ac") or [], now / 1000 if now > 1e11 else now


def from_opensky(body):
    # OpenSky sends lists in metric units: convert them to the same format as the other sources
    now = body.get("time") or time.time()
    aircraft = []
    for s in body.get("states") or []:
        icao, callsign, _, pos_time, _, lon, lat, alt_m, on_ground, speed_ms, track, climb_ms = s[:12]
        if lat is None or pos_time is None:
            continue
        aircraft.append({
            "hex": icao, "flight": callsign or "", "lat": lat, "lon": lon, "track": track,
            "alt_baro": "ground" if on_ground or alt_m is None else round(alt_m * 3.28084),
            "gs": speed_ms * 1.94384 if speed_ms is not None else None,
            "baro_rate": climb_ms * 196.85 if climb_ms is not None else 0,
            "seen_pos": max(0, now - pos_time),
        })
    return aircraft, now


# Airline names by their 3-letter ICAO code (from OpenFlights, with current names added)
with open(Path(__file__).with_name("airlines.csv"), encoding="utf-8") as f:
    AIRLINES = {row["ICAO"]: row["Airline"] for row in csv.DictReader(f)}


# Large and medium airports of the world (from OurAirports)
with open(Path(__file__).with_name("airports.csv"), encoding="utf-8") as f:
    AIRPORTS = list(csv.DictReader(f))


def airports_nearby():
    # Airports inside the country, plus large ones just across the border (like Basel's EuroAirport in France)
    found = []
    for a in AIRPORTS:
        lat, lon = float(a["Latitude"]), float(a["Longitude"])
        in_box = AREA["lat"][0] <= lat <= AREA["lat"][1] and AREA["lon"][0] <= lon <= AREA["lon"][1]
        if inside_country(lon, lat) or (in_box and a["Size"] == "large"):
            found.append({**a, "Latitude": lat, "Longitude": lon})
    return found


def airline_of(callsign):
    # Airline callsigns are 3 letters + a flight number (EWG94Z = Eurowings); private planes use their registration
    match = re.match(r"([A-Z]{3})\d", callsign)
    return AIRLINES.get(match.group(1), "") if match else ""


def inside_country(lon, lat):
    # Ray casting: count how many outline edges a line going east from the point crosses
    inside = False
    for (x1, y1), (x2, y2) in zip(OUTLINE, OUTLINE[1:] + OUTLINE[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def wait_text(seconds):
    minutes = int(seconds // 60)
    return f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m" if minutes else f"{int(seconds)}s"


def get_planes():
    # Ask every source that is due at the same time; if one fails or is slow, the others still work
    planes, counts = {}, {}
    t = time.time()
    due = [name for name in sources if t >= next_allowed.get(name, 0)]
    jobs = {name: pool.submit(fetch, sources[name]) for name in due}
    for name in sources:
        if name in jobs:
            try:
                last_result[name] = jobs[name].result()
                paused_reason.pop(name, None)
                next_allowed[name] = t + MIN_INTERVAL[name] - 0.5
            except requests.HTTPError as e:
                status = e.response.status_code
                if status == 429:   # too many requests: wait until the limit resets
                    h = e.response.headers
                    reset = (h.get("Retry-After") or h.get("x-ratelimit-reset")
                             or h.get("X-Rate-Limit-Retry-After-Seconds"))
                    wait = float(reset) if reset and reset.isdigit() else 60
                    paused_reason[name] = "limit reached"
                elif status in (401, 403):   # the source refuses us
                    wait, paused_reason[name] = 3600, "access refused"
                else:
                    wait, paused_reason[name] = 10, f"error {status}"
                next_allowed[name] = t + wait
                last_result.pop(name, None)
            except (requests.RequestException, ValueError):
                paused_reason[name] = "no answer"
                next_allowed[name] = t + REFRESH_SECONDS
                last_result.pop(name, None)
        if name not in last_result:
            wait = next_allowed.get(name, 0) - t
            counts[name] = paused_reason.get(name, "failed") + (f", retry in {wait_text(wait)}" if wait > 10 else "")
            continue
        # Use the latest answer (fresh, or kept from an earlier round for slow-paced sources)
        aircraft, now = last_result[name]
        counts[name] = len(aircraft)
        for plane in aircraft:
            plane = dict(plane)
            if plane.get("lat") is None:
                continue
            # Real moment of the position, comparable between networks
            plane["pos_time"] = now - plane.get("seen_pos", 0)
            # Slow-paced sources keep their planes until their next answer (moved forward meanwhile)
            if t - plane["pos_time"] > MAX_POSITION_AGE + MIN_INTERVAL[name]:
                continue
            # Same plane seen by several networks: keep the freshest position
            old = planes.get(plane.get("hex"))
            if old is None or plane["pos_time"] > old["pos_time"]:
                if old is not None:   # keep details only the other network knows (aircraft type...)
                    plane = {**old, **{k: v for k, v in plane.items() if v not in (None, "")}}
                planes[plane.get("hex")] = plane
    if not any(isinstance(c, int) for c in counts.values()):
        raise RuntimeError("no source answered")

    # 4. Extract the data
    data = []
    now = time.time()
    for plane in planes.values():
        lat, lon = plane.get("lat"), plane.get("lon")
        age = max(0.0, now - plane["pos_time"])
        # Move the plane forward to where it is now, using its speed and heading
        if plane.get("gs") and plane.get("track") is not None:
            dist_nm = plane["gs"] * age / 3600
            heading = math.radians(plane["track"])
            lat += dist_nm * math.cos(heading) / 60
            lon += dist_nm * math.sin(heading) / (60 * math.cos(math.radians(lat)))
        flight = (plane.get("flight") or plane.get("r") or plane.get("hex", "")).strip()
        data.append({
            "Flight": flight,
            "Airline": airline_of(flight),
            "Aircraft": plane.get("t", ""),
            "Altitude (ft)": plane.get("alt_baro"),
            "Speed (knots)": plane.get("gs"),
            "Climb (ft/min)": plane.get("baro_rate", plane.get("geom_rate", 0)),
            "Latitude": lat,
            "Longitude": lon,
            "Seen (s ago)": round(age, 1),
            "Heading": plane.get("track")
        })

    # 5. Convert to a DataFrame + data cleaning
    df = pd.DataFrame(data, columns=["Flight", "Airline", "Aircraft", "Altitude (ft)", "Speed (knots)",
                                     "Climb (ft/min)", "Latitude", "Longitude", "Seen (s ago)", "Heading"])
    received = len(df)
    df["Altitude (ft)"] = pd.to_numeric(df["Altitude (ft)"], errors="coerce")   # "ground" -> empty
    df = df.dropna(subset=["Latitude", "Longitude", "Altitude (ft)", "Speed (knots)"])
    df = df[[inside_country(lon, lat) for lon, lat in zip(df["Longitude"], df["Latitude"])]]
    df = df.drop_duplicates(subset="Flight")
    df["Altitude (m)"] = (df["Altitude (ft)"] * 0.3048).round().astype(int)
    df["Speed (km/h)"] = (df["Speed (knots)"] * 1.852).round().astype(int)
    df["Status"] = pd.to_numeric(df["Climb (ft/min)"], errors="coerce").fillna(0).apply(
        lambda v: "↑ Climbing" if v > 300 else ("↓ Descending" if v < -300 else "→ Cruising"))
    df = df[["Flight", "Airline", "Aircraft", "Altitude (m)", "Speed (km/h)", "Status", "Latitude", "Longitude",
             "Seen (s ago)", "Heading"]]
    df = df.sort_values("Altitude (m)", ascending=False).reset_index(drop=True)
    return df, received, counts


def make_table(df, received, counts, message):
    # 6. Display the results (a styled table that refreshes in place)
    per_source = "  ".join(f"{name}: {n}" for name, n in counts.items())
    table = Table(
        title=f"✈  Live planes above {COUNTRY}  ·  {datetime.now():%H:%M:%S}",
        caption=message or f"{len(df)} planes above {COUNTRY}  ·  {received} unique planes nearby  ·  "
                           f"updates every {REFRESH_SECONDS}s  ·  Ctrl + C to stop\n"
                           f"Planes received from each source → {per_source}",
        header_style="bold cyan", row_styles=["", "on grey11"], title_style="bold")

    for col in df.columns.drop("Heading"):
        table.add_column(col, justify="left" if col in ["Flight", "Airline", "Aircraft", "Status"] else "right", no_wrap=True)

    for _, row in df.head(30).iterrows():
        color = {"↑": "green", "↓": "yellow"}.get(row["Status"][0], "white")
        table.add_row(row["Flight"], row["Airline"], row["Aircraft"], f"{row['Altitude (m)']:,}",
                      f"{row['Speed (km/h)']}", f"[{color}]{row['Status']}[/]",
                      f"{row['Latitude']:.3f}", f"{row['Longitude']:.3f}", f"{row['Seen (s ago)']:.1f}")

    if df.empty:
        table.add_row("[dim]No planes right now[/]", "", "", "", "", "", "", "", "")
    return table


if __name__ == "__main__":
    df = pd.DataFrame(columns=["Flight", "Airline", "Aircraft", "Altitude (m)", "Speed (km/h)", "Status", "Latitude", "Longitude",
                               "Seen (s ago)", "Heading"])
    received, counts, message = 0, {}, "Loading..."

    try:
        with Live(console=Console(), auto_refresh=False) as live:
            next_tick = time.monotonic()
            while True:
                try:
                    df, received, counts = get_planes()
                    message = ""
                    # 7. Save the latest data to a CSV file (replaced each time)
                    df.to_csv("planes_live.csv", index=False, encoding="utf-8-sig")
                except Exception as e:
                    message = f"[red]Could not get new data: {e}[/]"

                live.update(make_table(df, received, counts, message), refresh=True)
                # Wait until the next exact tick (fetch time no longer adds to the delay)
                next_tick += REFRESH_SECONDS
                time.sleep(max(0.0, next_tick - time.monotonic()))
                next_tick = max(next_tick, time.monotonic())
    except KeyboardInterrupt:
        print("\nStopped. Latest data saved to planes_live.csv")
