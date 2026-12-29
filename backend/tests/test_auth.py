import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import passwords
from app.auth.models import Session
from app.auth.passwords import verify_password
from app.auth.ratelimit import LoginLimiter
from app.core.config import Settings
from app.users.models import Role, User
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
    assert stored == hashlib.sha256(client.cookies["session"].encode()).digest()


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
    assert "session" not in client.cookies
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
    assert "через 15 мин" in blocked.json()["error"]["message"]

    # The owner signs in from another address: someone else's attempts do not lock them out.
    other = make_client(ip="203.0.113.99")
    assert (await attempt(other, "student@demo.example", PASSWORD)).status_code == 200


async def test_limit_holds_for_parallel_requests(
    client: httpx.AsyncClient,
    make_user: MakeUser,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await make_user(Role.STUDENT)
    checks = 0

    async def counting(stored: str | None, password: str) -> bool:
        nonlocal checks
        checks += 1
        return await verify_password(stored, password)

    monkeypatch.setattr("app.auth.router.verify_password", counting)
    responses = await asyncio.gather(
        *(attempt(client, "student@demo.example", "неверный") for _ in range(20))
    )
    limit = settings.login_max_failures_per_account
    assert [r.status_code for r in responses].count(401) == limit
    # The refusal comes before the password check, not after it.
    assert checks == limit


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


@pytest.mark.parametrize("change", [{"password": "другой-пароль-777"}, {"is_active": False}])
async def test_sign_in_does_not_outlive_a_change_made_during_it(
    change: dict[str, object],
    client: httpx.AsyncClient,
    login: Login,
    make_user: MakeUser,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The administrator acts after the old password was checked, but before the session exists."""
    await make_user(Role.ADMIN)
    student = await make_user(Role.STUDENT)
    admin = await login("admin@demo.example")

    async def check_then_change(stored: str | None, password: str) -> bool:
        valid = await verify_password(stored, password)
        changed = await admin.patch(f"/api/admin/users/{student.id}", json=change)
        assert changed.status_code == 200
        return valid

    monkeypatch.setattr("app.auth.router.verify_password", check_then_change)
    assert (await attempt(client, "student@demo.example", PASSWORD)).status_code == 401
    alive = select(func.count()).where(Session.user_id == student.id, Session.revoked_at.is_(None))
    assert await db.scalar(alive) == 0


async def test_rejected_attempts_are_not_counted(
    client: httpx.AsyncClient, make_user: MakeUser, app: FastAPI, settings: Settings
) -> None:
    """A class signs in at once from one address: extra requests are refused, but not for long."""
    limit = settings.login_max_failures_per_ip
    for n in range(4):
        await make_user(Role.STUDENT, f"s{n}@demo.example")
    redis: Redis = app.state.redis
    await redis.set("login:ip:203.0.113.10", limit - 2, ex=60)

    emails = [f"s{n}@demo.example" for n in range(4)] * 3
    wave = await asyncio.gather(*(attempt(client, email, PASSWORD) for email in emails))
    assert {r.status_code for r in wave} == {200, 429}
    assert await redis.get("login:ip:203.0.113.10") == str(limit - 2).encode()
    assert (await attempt(client, "s0@demo.example", PASSWORD)).status_code == 200


async def test_new_sign_in_replaces_the_session_of_this_browser(
    login: Login, make_user: MakeUser, make_client: MakeClient, db: AsyncSession
) -> None:
    await make_user(Role.STUDENT)
    client = await login("student@demo.example")
    old = client.cookies["session"]
    assert (await attempt(client, "student@demo.example", PASSWORD)).status_code == 200

    thief = make_client()
    thief.cookies.set("session", old, domain="school.example", path="/api")
    assert (await thief.get("/api/auth/me")).status_code == 401
    # Dead sessions do not pile up in the table.
    await attempt(client, "student@demo.example", PASSWORD)
    assert (await db.scalar(select(func.count()).select_from(Session)) or 0) <= 2


async def test_email_in_decomposed_unicode_signs_in(
    login: Login, make_user: MakeUser, client: httpx.AsyncClient
) -> None:
    decomposed = "андрей@demo.example".replace("й", "и\u0306")
    await make_user(Role.STUDENT, decomposed)
    assert (await attempt(client, decomposed, PASSWORD)).status_code == 200


async def test_session_lives_as_long_as_configured(
    client: httpx.AsyncClient, make_user: MakeUser, db: AsyncSession, settings: Settings
) -> None:
    await make_user(Role.STUDENT)
    cookie = (await attempt(client, "student@demo.example", PASSWORD)).headers["set-cookie"]
    lifetime = timedelta(hours=settings.session_ttl_hours)
    assert f"Max-Age={int(lifetime.total_seconds())}" in cookie
    expires_at = await db.scalar(select(Session.expires_at))
    assert expires_at is not None
    assert abs(expires_at - datetime.now(UTC) - lifetime) < timedelta(minutes=1)


async def test_inactive_user_is_refused_even_with_a_live_session(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    """Blocking revokes sessions too. This is the second line of defence."""
    await make_user(Role.STUDENT)
    client = await login("student@demo.example")
    await db.execute(update(User).values(is_active=False))
    await db.commit()
    assert (await client.get("/api/auth/me")).status_code == 401


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_origin_is_checked_for_every_changing_method(
    method: str, make_client: MakeClient
) -> None:
    client = make_client(origin="https://evil.example")
    response = await client.request(method, "/api/admin/users/x")
    assert response.json()["error"]["code"] == "bad_origin"


async def test_counters_expire_and_attempts_do_not_extend_the_window(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    redis: Redis = app.state.redis
    await attempt(client, "student@demo.example", "неверный")
    keys = await redis.keys("login:*")
    assert len(keys) == 2
    for key in keys:
        assert await redis.ttl(key) > 0
        await redis.expire(key, 100)
    await attempt(client, "student@demo.example", "неверный")
    for key in keys:
        assert await redis.ttl(key) <= 100


async def test_success_resets_the_account_counter(
    client: httpx.AsyncClient, make_user: MakeUser, settings: Settings
) -> None:
    await make_user(Role.STUDENT)
    for _ in range(2):
        for _ in range(settings.login_max_failures_per_account - 1):
            refused = await attempt(client, "student@demo.example", "неверный")
            assert refused.status_code == 401
        assert (await attempt(client, "student@demo.example", PASSWORD)).status_code == 200


async def test_late_success_does_not_leave_an_eternal_counter(
    app: FastAPI, settings: Settings
) -> None:
    """The window ended while the password was being checked."""
    redis: Redis = app.state.redis
    await LoginLimiter(redis, settings).forget_success("a@demo.example", "203.0.113.10")
    assert await redis.keys("login:*") == []


async def test_unknown_email_takes_the_same_work(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def spy(stored: str, password: str) -> bool:
        seen.append(stored)
        return True

    monkeypatch.setattr(passwords, "_verify", spy)
    assert not await verify_password(None, "x")
    assert seen == [passwords._DUMMY_HASH]
