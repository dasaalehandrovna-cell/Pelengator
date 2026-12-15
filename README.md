# Peer Watchdog V3 — Multi Server

## Render

- Web Service, Python.
- Build Command: `pip install -r requirements.txt`
- Start Command: `python ping_server.py`
- Health Check Path: `/healthz`

Environment:

```
PING_ENABLED=1
PING_INTERVAL_SECONDS=600
PING_TIMEOUT_SECONDS=12
TARGET_URL=https://first.onrender.com
TARGET_URL_1=https://second.onrender.com
TARGET_URL_2=https://third.onrender.com
TARGET_URL_MINI=https://mini.onrender.com
TARGET_URL_REMINDER=https://reminder.onrender.com
TARGET_URL_100=https://another.onrender.com
```

Add any number of `TARGET_URL_...` keys, including names or numbers with gaps.
`TARGET_URL1`, `TARGET_URL2`, and the old `TARGET_URL` are also accepted.
Alternatively `TARGET_URLS` accepts a list separated by whitespace, commas or semicolons.
All modes can be combined; duplicate normalized URLs are skipped. Empty values are skipped.
After editing environment variables, save and redeploy/restart the service.

The watchdog appends `/keepalive` if missing, preserving the original behavior.
Each target has its own lightweight daemon thread; no shared work queue.
The first ping is after 5 seconds, then the configured interval (60–3600 s, default 600).
Network timeout: 1–120 seconds, default 12, per network operation, not a total wall-clock deadline.
HEAD is preferred; GET is used for unsupported HEAD or a non-2xx/3xx/4xx response.
HTTP 2xx–4xx counts as reachability (as in v2), not necessarily application health;
`endpoint_ok` distinguishes 2xx–3xx from other responses. See `/healthz` for per-target
counters, status, last error and timestamps, as well as legacy aggregate fields.
The health endpoint's `ok` means the watchdog itself is responding.
There is no hard-coded target-count limit. Real capacity depends on RAM, threads,
network, and hosting limits. Status is in-memory and resets on restart.
Render can suspend services according to its own plan and policies; a ping is not
an uptime guarantee. Keep URLs free of credentials; do not put secrets in target names.

No Flask or requests required. Start with `python ping_server.py`, not Gunicorn.
