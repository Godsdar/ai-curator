"""Permission table: every route × every role.

A new route missing from the table fails the test, so nobody forgets to decide who may use it.
"""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.main import ROUTERS
from app.users.models import Role
from tests.conftest import Login, MakeClient, MakeUser

GUEST = "guest"
ANYONE: set[str] = {GUEST, *Role}
SIGNED_IN: set[str] = set(Role)
ADMIN: set[str] = {Role.ADMIN}

ACCESS: dict[tuple[str, str], set[str]] = {
    ("GET", "/api/health/live"): ANYONE,
    ("GET", "/api/health/ready"): ANYONE,
    ("POST", "/api/auth/login"): ANYONE,
    ("POST", "/api/auth/logout"): ANYONE,
    ("GET", "/api/auth/me"): SIGNED_IN,
    ("GET", "/api/admin/users"): ADMIN,
    ("POST", "/api/admin/users"): ADMIN,
    ("PATCH", "/api/admin/users/{user_id}"): ADMIN,
}


def test_every_route_is_in_the_table(running_app: FastAPI) -> None:
    schema = running_app.openapi()["paths"]
    documented = {(method.upper(), path) for path, item in schema.items() for method in item}
    assert documented == set(ACCESS)

    # A route hidden from the API docs must not slip past the table either.
    declared = {
        (method, route.path)
        for router in ROUTERS
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }
    assert declared == set(ACCESS)


@pytest.mark.parametrize("who", sorted(ANYONE))
@pytest.mark.parametrize(("method", "path"), sorted(ACCESS))
async def test_access(
    who: str,
    method: str,
    path: str,
    login: Login,
    make_client: MakeClient,
    make_user: MakeUser,
) -> None:
    if who == GUEST:
        client = make_client()
    else:
        await make_user(Role(who))
        client = await login(f"{who}@demo.example")

    response = await client.request(method, path.format(user_id=uuid.uuid4()), json={})

    if who in ACCESS[method, path]:
        assert response.status_code not in {401, 403}, response.text
    else:
        # The refusal must come before field validation: an empty body must not make it a 422.
        assert response.status_code == (401 if who == GUEST else 403), response.text
