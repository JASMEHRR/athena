"""Hands the browser's saved Athena settings from the old address to the new one, once.

Athena listened on 127.0.0.1:8765 until 24 Nov 2026, then moved to config.PORT (8770),
because Post Studio needs 8765 for its Google sign-in. A browser keeps saved settings per
address: the theme, the narrator voice, one-shot ticks and unsent mock answers (every key
starting "athena-"). So on the first launch after the move, the launcher serves one small
page on the old address. That page reads those keys and opens the new address with them in
the URL fragment, which never leaves the browser, and web/index.html stores the ones the new
address does not have yet.

Nothing is deleted: the old copy stays in the browser, so ATHENA_PORT=8765 brings back
everything exactly as it was. Each launcher has its own flag ("app" for the Athena window,
"browser" for Open Athena), because they open different browsers with different storage.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from . import config

PREFIX = "athena-"
# Chromium refuses URLs over 2 MB; leave room for the address itself.
MAX_PAYLOAD_CHARS = 1_500_000
WAIT_SECONDS = 120.0

_PAGE = """<!doctype html>
<meta charset="utf-8">
<title>Athena is moving</title>
<p style="font:16px system-ui,sans-serif;padding:24px">Moving Athena to its new address&hellip;</p>
<script>
(function () {
  var target = __TARGET__;
  var prefix = __PREFIX__;
  var budget = __BUDGET__;
  var entries = [];
  try {
    for (var i = 0; i < localStorage.length; i++) {
      var k = localStorage.key(i);
      if (k && k.indexOf(prefix) === 0) entries.push([k, localStorage.getItem(k) || ""]);
    }
  } catch (e) { /* storage blocked: move without settings */ }
  // Smallest first, so the theme, voice and ticks always fit; only a huge unsent mock could be left behind.
  entries.sort(function (a, b) { return a[1].length - b[1].length; });
  var items = {};
  var size = 2;
  for (var j = 0; j < entries.length; j++) {
    var add = entries[j][0].length + entries[j][1].length + 8;
    if (size + add > budget) break;
    items[entries[j][0]] = entries[j][1];
    size += add;
  }
  var json = JSON.stringify(items);
  if (json !== "{}") {
    var bytes = new TextEncoder().encode(json);
    var bin = "";
    for (var n = 0; n < bytes.length; n++) bin += String.fromCharCode(bytes[n]);
    target += "#restore=" + btoa(bin).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
  }
  location.replace(target);
})();
</script>
"""


def page_html(new_url: str) -> bytes:
    """The hand-over page. The URL goes in as a JSON string with "<" escaped, so it cannot end the script."""
    literal = json.dumps(new_url).replace("<", "\\u003c")
    # Base64 grows the JSON by a third, so the budget is applied to the JSON before encoding.
    budget = int(MAX_PAYLOAD_CHARS * 3 / 4)
    html = _PAGE.replace("__TARGET__", literal).replace("__PREFIX__", json.dumps(PREFIX)).replace("__BUDGET__", str(budget))
    return html.encode("utf-8")


def flag_path(launcher: str) -> Path:
    return config.DATA_DIR / f"carried-over-{launcher}.txt"


class HandOver:
    """One page on the old address. Stops once it has been served, or after `timeout_s`."""

    def __init__(self, server: HTTPServer, flag: Path, served: threading.Event, timeout_s: float) -> None:
        self._server = server
        self._timeout = timeout_s
        self.served = served
        self.flag = flag
        host, port = server.server_address[:2]
        self.url = f"http://{host}:{port}/"
        self._thread = threading.Thread(target=server.serve_forever, name="athena-carryover", daemon=True)
        self._thread.start()

    def wait(self) -> bool:
        """Blocks until the page was served or the time ran out, then frees the port. True if served."""
        served = self.served.wait(self._timeout)
        self._server.shutdown()
        self._server.server_close()
        return served


def _handler(new_url: str, flag: Path, served: threading.Event) -> type[BaseHTTPRequestHandler]:
    body = page_html(new_url)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
            if self.path.split("?")[0] == "/favicon.ico":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            try:
                flag.parent.mkdir(parents=True, exist_ok=True)
                flag.write_text(f"{datetime.now(config.TZ).isoformat()} -> {new_url}\n", encoding="utf-8")
            except OSError as exc:
                # Without the flag the hand-over runs again next launch, which is harmless:
                # the new address only takes keys it does not have yet.
                self.log_error("could not write %s: %s", flag, exc)
            served.set()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (http.server's signature)
            # pythonw has no console (sys.stderr is None), so the default logger would crash.
            return

    return Handler


def start(launcher: str, new_url: str | None = None, port: int | None = None, timeout_s: float = WAIT_SECONDS) -> HandOver | None:
    """Starts the hand-over page if this launcher has not moved yet and the old port is free.

    Returns None when there is nothing to do: already moved, Athena itself still runs on the
    old port, or something else (Post Studio) holds it. A skipped hand-over is retried on the
    next launch, and the settings stay safe in the browser meanwhile.
    """
    if config.PORT == config.LEGACY_PORT:
        return None
    flag = flag_path(launcher)
    if flag.exists():
        return None
    target = new_url or f"http://{config.HOST}:{config.PORT}/"
    served = threading.Event()
    try:
        server = HTTPServer((config.HOST, config.LEGACY_PORT if port is None else port), _handler(target, flag, served))
    except OSError:
        return None
    return HandOver(server, flag, served, timeout_s)
