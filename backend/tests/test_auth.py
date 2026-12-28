import asyncio
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Session
from app.core.config import Settings
from app.users.models import Role
from tests.conftest import ORIGIN, PASSWORD, Login, MakeClient, MakeUser


async def attempt(client: httpx.AsyncClient, email: str, password: str) -> httpx.Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


async def test_login_opens_session(client: httpx.AsyncClient, make_user: MakeUser) -> None:
    await make_user(Role.STUDENT)
    assert (await client.get("/api/auth/me")).status_code == 401

    response = await attempt(client, " Student@Demo.example ", PASSWORD)
    assert response.status_code == 200
    assert response.json()["role"] == "student"
    assert "password" not in response.text

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "student@demo.example"


async def test_cookie_is_hidden_from_scripts(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    await make_user(Role.STUDENT)
    cookie = (await attempt(client, "student@demo.example", PASSWORD)).headers["set-cookie"]
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/api"):
        assert part in cookie


async def test_database_keeps_only_token_hash(
    client: httpx.AsyncClient, make_user: MakeUser, db: AsyncSession
) -> None:
    await make_user(Role.STUDENT)
    await attempt(client, "student@demo.example", PASSWORD)
    stored = await db.scalar(select(Session.token_hash))
    assert stored is not None
    assert len(stored) == 32
    assert client.cookies["session"].encode() != stored


async def test_wrong_password_and_unknown_email_look_the_same(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    await make_user(Role.STUDENT)
    wrong = await attempt(client, "student@demo.example", "неверный")
    unknown = await attempt(client, "nobody@demo.example", "неверный")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


async def test_logout_revokes_session_on_server(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.STUDENT)
    client = await login("student@demo.example")
    token = client.cookies["session"]

    assert (await client.post("/api/auth/logout")).status_code == 204
    # Bring back the stolen cookie: signing out must work against it too.
    client.cookies.set("session", token, domain="school.example", path="/api")
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_expired_session_is_rejected(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    await make_user(Role.STUDENT)
    client = await login("student@demo.example")
    await db.execute(update(Session).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    await db.commit()
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_request_from_other_site_is_rejected(
    make_client: MakeClient, make_user: MakeUser
) -> None:
    await make_user(Role.STUDENT)
    for origin in ("https://evil.example", "null", f"{ORIGIN}.evil.example", None):
        response = await attempt(make_client(origin=origin), "student@demo.example", PASSWORD)
        assert response.status_code == 403, origin
        assert response.json()["error"]["code"] == "bad_origin"


async def test_account_limit(
    make_client: MakeClient, make_user: MakeUser, settings: Settings
) -> None:
    await make_user(Role.STUDENT)
    client = make_client()
    for _ in range(settings.login_max_failures_per_account):
        assert (await attempt(client, "student@demo.example", "неверный")).status_code == 401

    blocked = await attempt(client, "student@demo.example", PASSWORD)
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= settings.login_window_seconds

    # The owner signs in from another address: someone else's attempts do not lock them out.
    other = make_client(ip="203.0.113.99")
    assert (await attempt(other, "student@demo.example", PASSWORD)).status_code == 200


async def test_limit_holds_for_parallel_requests(
    client: httpx.AsyncClient, make_user: MakeUser, settings: Settings
) -> None:
    await make_user(Role.STUDENT)
    responses = await asyncio.gather(
        *(attempt(client, "student@demo.example", "неверный") for _ in range(20))
    )
    checked = [r for r in responses if r.status_code == 401]
    assert len(checked) == settings.login_max_failures_per_account


async def test_ip_limit_ignores_successful_logins(
    client: httpx.AsyncClient, make_user: MakeUser, app: FastAPI, settings: Settings
) -> None:
    await make_user(Role.STUDENT)
    for _ in range(3):
        assert (await attempt(client, "student@demo.example", PASSWORD)).status_code == 200
    redis: Redis = app.state.redis
    assert await redis.get("login:ip:203.0.113.10") == b"0"

    for n in range(settings.login_max_failures_per_ip):
        assert (await attempt(client, f"u{n}@demo.example", "неверный")).status_code == 401
    assert (await attempt(client, "new@demo.example", "неверный")).status_code == 429


async def test_login_works_without_redis(
    client: httpx.AsyncClient, make_user: MakeUser, app: FastAPI
) -> None:
    await make_user(Role.STUDENT)
    working = app.state.redis
    app.state.redis = Redis.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.2)
    try:
        assert (await attempt(client, "student@demo.example", PASSWORD)).status_code == 200
        ready = await client.get("/api/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"postgres": "ok", "redis": "error"}
    finally:
        await app.state.redis.aclose()
        app.state.redis = working
