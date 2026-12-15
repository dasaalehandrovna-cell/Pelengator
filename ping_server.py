"""Multi-server Render peer watchdog. Start: python ping_server.py."""
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

VERSION = "peer_watchdog_v3"
STARTED_AT = time.time()
INCOMING_AT = 0.0


def env_bool(name, default=True):
    return os.getenv(name, "1" if default else "0").strip().lower() in {"1", "true", "yes", "on", "y", "да"}


def env_int(name, default, minimum, maximum):
    try:
        return max(minimum, min(maximum, int(os.getenv(name, str(default)))))
    except (ValueError, TypeError):
        return default


def normalize(raw):
    raw = raw.strip().rstrip("/")
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urlsplit(raw)
        if (p.scheme not in {"http", "https"} or not p.hostname or p.username is not None
                or any(c.isspace() for c in p.netloc) or p.port == 0):
            return ""
        path = p.path.rstrip("/")
        if not path.endswith("/keepalive"):
            path += "/keepalive"
        return urlunsplit((p.scheme, p.netloc, path, "", ""))
    except ValueError:
        return ""


def discover(environ):
    """No hard-coded target count; numbered/named keys need not be contiguous."""
    targets, invalid, seen = {}, [], set()
    for key in sorted(environ):
        if key == "TARGET_URLS":
            entries = [(f"{key}[{i}]", item) for i, item in enumerate(re.split(r"[,;\n\r\s]+", environ[key].strip()), 1)]
        elif re.fullmatch(r"TARGET_URL(?:_\w+|\d+)?", key):
            entries = [(key, environ[key])]
        else:
            continue
        for label, raw in entries:
            if not raw.strip():
                continue
            url = normalize(raw)
            if not url:
                invalid.append(label)
            elif url not in seen:
                seen.add(url)
                targets[label] = url
    return targets, invalid


def initial_state():
    return dict(last_attempt_at=0.0, last_ok_at=0.0, last_error="", last_status=None,
                endpoint_ok=None, ok_count=0, fail_count=0)


def http_status(url, method, timeout):
    req = Request(url, method=method, headers={"User-Agent": VERSION + "-peer-watchdog", "Cache-Control": "no-cache"})
    try:
        with urlopen(req, timeout=timeout) as response:
            return int(response.status)
    except HTTPError as exc:
        # HTTP responses, including 4xx/5xx, are meaningful; never read the body.
        try:
            return int(exc.code)
        finally:
            exc.close()


class Watchdog:
    def __init__(self):
        self.targets, self.invalid = discover(os.environ)
        self.states = {name: initial_state() for name in self.targets}
        self.interval = env_int("PING_INTERVAL_SECONDS", 600, 60, 3600)
        self.timeout = env_int("PING_TIMEOUT_SECONDS", 12, 1, 120)
        self.enabled = env_bool("PING_ENABLED")
        self.stop = threading.Event()

    def ping_once(self, name):
        # Each worker owns its own record. Publish a replacement snapshot, not
        # a series of shared mutations; no global application lock or queue.
        old = self.states[name]
        current = dict(old, last_attempt_at=time.time())
        self.states[name] = current
        url = self.targets[name]
        status = None
        try:
            status = http_status(url, "HEAD", self.timeout)
            if status in (405, 501) or not (200 <= status < 500):
                status = http_status(url, "GET", self.timeout)
            reached = 200 <= status < 500  # Preserve v2 reachability semantics.
            error = "" if reached else f"HTTP {status}"
        except Exception as exc:
            reached = False
            error = str(exc)[:400]
        result = dict(current, last_status=status, last_error=error,
                      endpoint_ok=(200 <= status < 400) if status is not None else False)
        if reached:
            result.update(last_ok_at=time.time(), ok_count=old["ok_count"] + 1)
        else:
            result["fail_count"] = old["fail_count"] + 1
        self.states[name] = result
        print(f"[PEER] {'OK' if reached else 'ERROR'} {name} HTTP {status} {error}; interval={self.interval}s", flush=True)
        return reached

    def worker(self, name):
        if self.stop.wait(5):
            return
        while not self.stop.is_set():
            started = time.monotonic()
            self.ping_once(name)
            if self.stop.wait(max(0, self.interval - (time.monotonic() - started))):
                return

    def start(self):
        print(f"[PEER] {VERSION}: {len(self.targets)} targets, enabled={self.enabled}, invalid={self.invalid}", flush=True)
        if self.enabled:
            for name in self.targets:
                threading.Thread(target=self.worker, args=(name,), name=f"peer-{name}", daemon=True).start()

    def health(self):
        states = {name: state.copy() for name, state in self.states.items()}
        latest = max(states.values(), key=lambda s: s['last_attempt_at'], default=initial_state())
        return dict(ok=True, version=VERSION, target_configured=bool(states),
                    target_count=len(states), invalid_targets=self.invalid,
                    ping_enabled=self.enabled, interval_seconds=self.interval,
                    timeout_seconds=self.timeout, started_at=STARTED_AT, incoming_at=INCOMING_AT,
                    last_ok_at=max((s['last_ok_at'] for s in states.values()), default=0.0),
                    last_status=latest['last_status'], last_error=latest['last_error'],
                    ok_count=sum(s['ok_count'] for s in states.values()),
                    fail_count=sum(s['fail_count'] for s in states.values()),
                    targets=states)


class Handler(BaseHTTPRequestHandler):
    def respond(self, head=False):
        global INCOMING_AT
        if urlsplit(self.path).path not in ("/", "/healthz", "/keepalive"):
            self.send_error(404)
            return
        INCOMING_AT = time.time()
        body = b"" if head else json.dumps(self.server.watchdog.health(), ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_GET(self):
        self.respond()

    def do_HEAD(self):
        self.respond(head=True)

    def log_message(self, format, *args):
        # Avoid wasting Render log volume on routine incoming pings.
        if len(args) > 1 and str(args[1]) != "200":
            super().log_message(format, *args)


def main():
    watchdog = Watchdog()
    port = env_int("PORT", 10000, 1, 65535)
    with ThreadingHTTPServer(("0.0.0.0", port), Handler) as server:
        server.watchdog = watchdog
        watchdog.start()
        try:
            server.serve_forever()
        finally:
            watchdog.stop.set()


if __name__ == "__main__":
    main()
