import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from planes_live import COUNTRIES, COUNTRY, OUTLINE, REFRESH_SECONDS, airports_nearby, get_planes

# Settings
PORT = 8000
PAGE = Path(__file__).with_name("planes_web.html")
AIRPORTS = airports_nearby()

# Latest data, shared by every browser tab (only this thread talks to the APIs)
latest = {"planes": [], "received": 0, "counts": {}, "updated": None, "error": "Loading..."}
lock = threading.Lock()


def update_loop():
    next_tick = time.monotonic()
    while True:
        try:
            df, received, counts = get_planes()
            # 7. Save the latest data to a CSV file (replaced each time)
            df.to_csv("planes_live.csv", index=False, encoding="utf-8-sig")
            planes = json.loads(df.to_json(orient="records"))
            with lock:
                latest.update(planes=planes, received=received, counts=counts,
                              updated=time.time(), error=None)
        except Exception as e:
            with lock:
                latest["error"] = f"Could not get new data: {e}"
        # Wait until the next exact tick
        next_tick += REFRESH_SECONDS
        time.sleep(max(0.0, next_tick - time.monotonic()))
        next_tick = max(next_tick, time.monotonic())


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/planes":
            with lock:
                body = json.dumps({**latest, "refresh": REFRESH_SECONDS, "server_time": time.time(),
                                   "country": COUNTRY, "center": COUNTRIES[COUNTRY]["center"],
                                   "zoom": COUNTRIES[COUNTRY]["zoom"], "outline": OUTLINE,
                                   "airports": AIRPORTS})
            self.send(body.encode(), "application/json")
        elif self.path in ("/", "/index.html"):
            self.send(PAGE.read_bytes(), "text/html; charset=utf-8")
        else:
            self.send_error(404)

    def send(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass   # keep the terminal quiet


if __name__ == "__main__":
    threading.Thread(target=update_loop, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://localhost:{PORT}"
    print(f"✈  Live planes interface running at {url}  ·  Ctrl + C to stop")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Latest data saved to planes_live.csv")
