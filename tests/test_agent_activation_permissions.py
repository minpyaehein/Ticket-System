"""Agent accounts must never receive record Activate/Deactivate controls."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.orm import Session
from starlette.requests import Request

import main


def make_request(path: str = "/api/contacts/1/toggle-active") -> Request:
    raw_path = path.encode("ascii")
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": raw_path,
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8000),
        }
    )


AGENT = {"role": "agent", "user_id": 31, "fullname": "Test Agent"}


def no_database_session() -> Session:
    """Type the intentional None sentinel used by pre-database permission tests."""
    return cast(Session, None)


@pytest.mark.parametrize(
    "resource",
    [
        "tickets",
        "customers",
        "projects",
        "contracts",
        "plans",
        "contacts",
        "assets",
        "services",
        "teams",
        "unknown-resource",
    ],
)
def test_agent_generic_toggle_endpoint_always_returns_403(resource: str) -> None:
    with pytest.raises(HTTPException) as exc:
        main.toggle_resource_active(
            resource,
            "1",
            make_request(f"/api/{resource}/1/toggle-active"),
            db=no_database_session(),
            actor=AGENT,
        )
    assert exc.value.status_code == 403


def test_agent_customer_specific_toggle_endpoint_returns_403() -> None:
    with pytest.raises(HTTPException) as exc:
        main.toggle_customer_active(
            1,
            make_request("/api/customers/1/toggle-active"),
            db=no_database_session(),
            actor=AGENT,
        )
    assert exc.value.status_code == 403


def test_agent_customer_group_toggle_endpoint_returns_403() -> None:
    with pytest.raises(HTTPException) as exc:
        main.toggle_customer_group_active(
            make_request("/api/customers/toggle-group-active"),
            customer_ids="1,2",
            db=no_database_session(),
            actor=AGENT,
        )
    assert exc.value.status_code == 403


def test_agent_user_toggle_endpoint_returns_403() -> None:
    with pytest.raises(HTTPException) as exc:
        main.toggle_user_active(
            1,
            make_request("/api/users/1/toggle-active"),
            db=no_database_session(),
            actor=AGENT,
        )
    assert exc.value.status_code == 403


def test_agent_cannot_patch_contact_active_flag_or_edit_contact() -> None:
    # Contacts are read-only for Agents; this prevents bypassing hidden buttons
    # by sending active=false or other Contact edits through PUT/PATCH directly.
    with pytest.raises(HTTPException) as exc:
        main.update_resource(
            "contacts",
            "1",
            {"active": False},
            make_request("/api/contacts/1"),
            BackgroundTasks(),
            db=no_database_session(),
            actor=AGENT,
        )
    assert exc.value.status_code == 403


def test_admin_is_still_authorized_by_the_activation_guard() -> None:
    # The generic endpoint now passes the role guard for Admin and proceeds to
    # resource validation (unknown resource -> 404, not a permission failure).
    with pytest.raises(HTTPException) as exc:
        main.toggle_resource_active(
            "unknown-resource",
            "1",
            make_request("/api/unknown-resource/1/toggle-active"),
            db=no_database_session(),
            actor={"role": "admin", "user_id": 1, "fullname": "Admin"},
        )
    assert exc.value.status_code == 404


def test_frontend_activation_controls_are_admin_only() -> None:
    app_js = (Path(main.BASE_DIR) / "js" / "app.js").read_text(encoding="utf-8")
    assert "if (currentUser?.role !== 'admin') return '';" in app_js
    assert "if (currentUser?.role !== 'admin') return view;" in app_js
    assert "const canManage = currentUser?.role === 'admin';" in app_js
    assert "const agentCanToggle" not in app_js
