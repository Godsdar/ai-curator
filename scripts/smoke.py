"""Checks the running stack through Nginx, from the outside, as a browser sees it.

Run after "make up" and "make demo": python3 scripts/smoke.py
Standard library only, so it does not depend on the backend environment.
"""

import http.client
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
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
    # Bytes are a file, anything else is JSON.
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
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

# The whole way of a file: Nginx, API, database, scheduler, RabbitMQ, worker.
cookies = {who: login(f"{who}@demo.example")[1] for who in ("teacher", "student", "student2")}


def get(path, who):
    status, _, body = call("GET", path, Cookie=cookies[who])
    return status, json.loads(body)


def upload(lesson, name, content, who="teacher"):
    status, _, body = call(
        "POST", f"/api/lessons/{lesson}/materials", content, Cookie=cookies[who],
        Content_Type="application/octet-stream",
        Content_Disposition=f"attachment; filename*=UTF-8''{quote(name)}",
    )
    return status, json.loads(body)


def finished(material):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = get(f"/api/materials/{material}", "teacher")[1]
        if result["status"] in ("ready", "failed"):
            return result
        time.sleep(0.3)
    return {"status": "still waiting after 30 seconds", "error_code": None, "chunks": []}


course = next(c["id"] for c in get("/api/courses", "teacher")[1]["items"] if c["is_demo"])
check("student: own course", get(f"/api/courses/{course}", "student")[0], 200)
check("other student: list of courses", get("/api/courses", "student2")[1], {"items": []})
check("other student: the same course", get(f"/api/courses/{course}", "student2")[0], 404)

lessons = [x["id"] for x in get(f"/api/courses/{course}", "teacher")[1]["lessons"]]
demo = get(f"/api/lessons/{lessons[0]}/materials", "teacher")[1]["items"][0]
check("demo material", finished(demo["id"])["status"], "ready")

# Bytes after the end of a PDF change its checksum, so a repeated run is not a duplicate.
pdf = (ROOT / "backend/tests/files/lesson.pdf").read_bytes() + f"%{secrets.token_hex(8)}".encode()
check("student: upload", upload(lessons[0], "a.pdf", pdf, "student")[0], 403)
status, material = upload(lessons[0], "урок.pdf", pdf)
check("teacher: upload", status, 202)
result = finished(material["id"])
check("PDF is processed", (result["status"], "Индекс ускоряет" in str(result["chunks"])), ("ready", True))
check("the same file again", upload(lessons[0], "b.pdf", pdf)[0], 409)
broken = upload(lessons[0], "broken.pdf", pdf[:3000] + secrets.token_bytes(8))[1]
check("broken PDF", finished(broken["id"])["error_code"], "broken_file")
status, reply = upload(lessons[0], "big.md", b"a" * (20 * 1024 * 1024 + 1))
check("file above the limit", (status, reply["error"]["message"]), (413, "Файл больше 20 МБ"))
for item in (material, broken):
    removed = call("DELETE", f"/api/materials/{item['id']}", Cookie=cookies["teacher"])[0]
    check(f"{item['original_name']} is deleted", removed, 204)



def slow_upload():
    """Sends the beginning of a file and waits, without signing in."""
    site = urlsplit(SITE)
    kind = http.client.HTTPSConnection if site.scheme == "https" else http.client.HTTPConnection
    connection = kind(site.netloc, timeout=3)
    connection.putrequest("POST", f"/api/lessons/{lessons[0]}/materials")
    connection.putheader("Content-Length", "1000000")
    connection.endheaders(b"beginning")
    return connection


# Nginx receives a file before the API sees who sends it, so it has to limit them by itself.
connections = [slow_upload() for _ in range(6)]
check("sixth upload at once", connections[-1].getresponse().status, 429)
for connection in connections:
    connection.close()

# The curator. In CI the model is an imitation, but the way of the answer is the real one.
def ask(text):
    """The events of an answer and the number of moments at which something arrived."""
    thread = json.loads(call("POST", f"/api/courses/{course}/threads", Cookie=cookies["student"])[2])
    body = json.dumps({"text": text, "client_message_id": str(uuid.uuid4())}).encode()
    request = urllib.request.Request(
        f"{SITE}/api/threads/{thread['id']}/messages", data=body,
        headers={"Content-Type": "application/json", "Origin": SITE, "Cookie": cookies["student"]},
    )
    events, moments, last = {}, 0, 0
    with urllib.request.urlopen(request, timeout=200) as response:
        for line in response:
            # What Nginx had collected would be read within microseconds.
            moments += time.monotonic() - last > 0.01
            last = time.monotonic()
            if line.startswith(b"event: "):
                name = line[7:].strip().decode()
            elif line.startswith(b"data: "):
                events[name] = json.loads(line[6:])
    return events, moments


# A new ending every time: the same question would get a ready answer from the cache.
events, moments = ask(f"Почему индекс ускоряет поиск? {secrets.token_hex(4)}")
check("answer has a link to a lesson", events.get("citation", {}).get("lesson_id") in lessons, True)
check("answer ends properly", "done" in events and "error" not in events, True)
check("answer arrives in pieces", moments > 3, True)

# A refusal is never cached. No random ending here: the imitation might find it similar to something.
question = "Расписание каникул"
known = {h["id"] for h in get("/api/handoffs", "teacher")[1]["items"]}
events, _ = ask(question)
check("question about something else", events.get("refusal", {}).get("reason"), "no_material")
waiting = [h for h in get("/api/handoffs", "teacher")[1]["items"] if h["id"] not in known]
check("the teacher sees it", [h["question"] for h in waiting], [question])
for item in waiting:
    path = f"/api/handoffs/{item['id']}/close"
    check("the teacher closes it", call("POST", path, Cookie=cookies["teacher"])[0], 204)

# The numbers for Prometheus are for the school only.
for path in ("/metrics", "/api/metrics", "/api/../metrics", "/api/health/%2e%2e/%2e%2e/metrics"):
    check(f"closed: {path}", "curator_" in call("GET", path)[2], False)

if SITE.startswith("https://"):
    check("HSTS", call("GET", "/")[1].get("Strict-Transport-Security"), "max-age=63072000")
    reply = call("POST", "/api/auth/login",
                 {"email": "student@demo.example", "password": ENV["DEMO_PASSWORD"]})
    check("the cookie never leaves over http", "Secure" in (reply[1].get("Set-Cookie") or ""), True)

# A forged X-Forwarded-For must not give an extra attempt.
# A new address every time, so that a repeated run does not hit the previous counter.
victim = f"nobody-{secrets.token_hex(4)}@demo.example"
attempts = [
    login(victim, "wrong password", X_Forwarded_For=f"10.0.0.{n}")[0] for n in range(6)
]
check("password guessing is stopped", attempts, [401] * 5 + [429])

sys.exit(f"Failures: {failed}" if failed else 0)
