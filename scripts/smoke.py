"""Проверка запущенного стенда через Nginx, снаружи, как её видит браузер.

Запуск после make up и make demo: python3 scripts/smoke.py
Только стандартная библиотека, чтобы не зависеть от окружения backend.
"""

import json
import re
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

ENV = dict(
    line.split("=", 1)
    for line in (Path(__file__).resolve().parent.parent / ".env").read_text("utf-8").splitlines()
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
    print(f"{'ok  ' if ok else 'СБОЙ'} {name}" + ("" if ok else f": {actual!r}, ждали {expected!r}"))


check("готовность", json.loads(call("GET", "/api/health/ready")[2]), {"postgres": "ok", "redis": "ok"})

for who, expected in (("student", 403), ("teacher", 403), ("admin", 200)):
    status, cookie = login(f"{who}@demo.example")
    check(f"{who}: вход", status, 200)
    check(f"{who}: список пользователей", call("GET", "/api/admin/users", Cookie=cookie)[0], expected)

check("гость: список пользователей", call("GET", "/api/admin/users")[0], 401)
check("чужой сайт", call("POST", "/api/auth/logout", Origin="https://evil.example")[0], 403)

status, headers, html = call("GET", "/users")
check("страница по прямому адресу", status, 200)
check("политика содержимого", "default-src 'self'" in (headers.get("Content-Security-Policy") or ""), True)
script = re.search(r'src="([^"]+)"', html)
check("скрипт кэшируется надолго", "immutable" in (call("GET", script[1])[1].get("Cache-Control") or ""), True)
check("шрифт", call("GET", "/fonts/golos-cyrillic.woff2")[1].get("Content-Type"), "font/woff2")

# Поддельный X-Forwarded-For не должен давать новую попытку.
# Адрес каждый раз новый, чтобы повторный запуск не наткнулся на прошлый счётчик.
victim = f"nobody-{secrets.token_hex(4)}@demo.example"
attempts = [
    login(victim, "неверный пароль", X_Forwarded_For=f"10.0.0.{n}")[0] for n in range(6)
]
check("подбор пароля остановлен", attempts, [401] * 5 + [429])

sys.exit(f"Сбоев: {failed}" if failed else 0)
