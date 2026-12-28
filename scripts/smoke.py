"""Checks the running stack through Nginx, from the outside, as a browser sees it.

Run after "make up" and "make demo": python3 scripts/smoke.py
Standard library only, so it does not depend on the backend environment.
"""

import json
import re
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
if not ENV_FILE.exists():
    sys.exit('No .env file, run "make env"')
ENV = dict(
    line.split("=", 1)
    for line in ENV_FILE.read_text("utf-8").splitlines()
    if "=" in line and not line.startswith("#")
)
SITE = ENV["PUBLIC_ORIGIN"]
failed = 0


def call(method, path, body=None, **headers):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(SITE + path, data=data, method=method)
    for name, value in {"Content-Type": "application/json", "Origin": SITE, **headers}.items():
        request.add_header(name.replace("_", "-"), value)
    try:
        response = urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    return response.status, response.headers, response.read().decode(errors="replace")


def login(email, password=ENV["DEMO_PASSWORD"], **headers):
    status, reply, _ = call(
        "POST", "/api/auth/login", {"email": email, "password": password}, **headers
    )
    return status, (reply.get("Set-Cookie") or "").split(";")[0]


def check(name, actual, expected):
    global failed
    ok = actual == expected
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": {actual!r}, expected {expected!r}"))


check("ready", json.loads(call("GET", "/api/health/ready")[2]), {"postgres": "ok", "redis": "ok"})

for who, expected in (("student", 403), ("teacher", 403), ("admin", 200)):
    status, cookie = login(f"{who}@demo.example")
    check(f"{who}: sign-in", status, 200)
    check(f"{who}: list of users", call("GET", "/api/admin/users", Cookie=cookie)[0], expected)

check("guest: list of users", call("GET", "/api/admin/users")[0], 401)
check("request from another site", call("POST", "/api/auth/logout", Origin="https://evil.example")[0], 403)

status, headers, html = call("GET", "/users")
check("page by direct address", status, 200)
check("content security policy", "default-src 'self'" in (headers.get("Content-Security-Policy") or ""), True)
script = re.search(r'src="([^"]+)"', html)
check("script is cached for long", "immutable" in (call("GET", script[1])[1].get("Cache-Control") or ""), True)
check("font", call("GET", "/fonts/golos-cyrillic.woff2")[1].get("Content-Type"), "font/woff2")

check("missing file is not a page", call("GET", "/nothing.js")[0], 404)
check("hidden file", call("GET", "/.env")[0], 404)
check("page is compressed", call("GET", script[1], Accept_Encoding="gzip")[1].get("Content-Encoding"), "gzip")
status, headers, body = call("POST", "/api/auth/login", {"email": "a" * 1_100_000, "password": "x"})
check("too large request", (status, json.loads(body)["error"]["code"]), (413, "too_large"))
check("API answers are not sniffed", headers.get("X-Content-Type-Options"), "nosniff")

# A forged X-Forwarded-For must not give an extra attempt.
# A new address every time, so that a repeated run does not hit the previous counter.
victim = f"nobody-{secrets.token_hex(4)}@demo.example"
attempts = [
    login(victim, "wrong password", X_Forwarded_For=f"10.0.0.{n}")[0] for n in range(6)
]
check("password guessing is stopped", attempts, [401] * 5 + [429])

sys.exit(f"Failures: {failed}" if failed else 0)
