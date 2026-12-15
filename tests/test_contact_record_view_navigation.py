"""Regression coverage for Contact View routing and its company-specific Back link."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

import main


def make_request(raw_query: str) -> Request:
    query_bytes = raw_query.encode("ascii")
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/contact-detail-by-name",
            "raw_path": b"/api/contact-detail-by-name",
            "query_string": query_bytes,
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8000),
        }
    )


def make_db():
    engine = create_engine("sqlite:///:memory:")
    main.Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, session_factory()


def test_name_based_contact_detail_resolves_the_contact_inside_zinn():
    engine, db = make_db()
    actor = {"role": "admin", "user_id": 1, "fullname": "Admin"}
    try:
        company = main.Customer(customer_name="Zinn", email="zinn@example.test")
        db.add(company)
        db.flush()
        contact = main.Contact(
            customer_id=company.customer_id,
            fullname="Zaw Zaw",
            job_title="Technical",
            type="Technical",
            phone="0912345678",
            email="zaw@example.test",
            active=True,
        )
        db.add(contact)
        db.commit()

        result = main.get_contact_detail_by_name(
            make_request("Zinn'sZaw%20Zaw"), db, actor
        )

        assert result["contact_id"] == contact.contact_id
        assert result["fullname"] == "Zaw Zaw"
        assert result["customer_name"] == "Zinn"
    finally:
        db.close()
        engine.dispose()


def test_click_context_fallback_uses_contacts_endpoint_not_teams():
    engine, db = make_db()
    actor = {"role": "admin", "user_id": 1, "fullname": "Admin"}
    try:
        company = main.Customer(customer_name="Zinn", email="zinn2@example.test")
        db.add(company)
        db.flush()
        contact = main.Contact(
            customer_id=company.customer_id,
            fullname="Zaw Zaw",
            job_title="Technical",
            type="Technical",
            active=True,
        )
        db.add(contact)
        db.commit()

        # This is the exact fallback call made by app.js when a Contact View click
        # has tab-scoped context but browser URL normalization prevents name parsing.
        result = main.get_resource(
            "contacts",
            str(contact.contact_id),
            db,
            actor,
            customer_id=company.customer_id,
            company_id=None,
            customer_ids=None,
            customer=None,
        )
        assert result["contact_id"] == contact.contact_id
        assert result["customer_id"] == company.customer_id
        assert result["customer_name"] == "Zinn"
    finally:
        db.close()
        engine.dispose()


def test_frontend_remembers_the_clicked_contact_route_and_returns_to_its_company():
    base = Path(main.BASE_DIR)
    app_js = (base / "js" / "app.js").read_text(encoding="utf-8")
    main_py = (base / "main.py").read_text(encoding="utf-8")
    contacts_html = (base / "contacts.html").read_text(encoding="utf-8")
    detail_html = (base / "record-detail.html").read_text(encoding="utf-8")

    assert 'data-contact-route-query="${esc(viewRouteQuery)}"' in app_js
    assert "contactRecordContextMatchesRoute" in app_js
    assert (
        "const isContactRecordRoute = Boolean(contactRecordNameRoute || contactRecordContextMatchesRoute);"
        in app_js
    )
    assert (
        "api(`/api/contacts/${encodeURIComponent(recordId)}${contactScopeQuery}`)"
        in app_js
    )
    assert "contactCompanyUrl(resolvedCustomerName)" in app_js
    assert (
        "routeQuery" in app_js
        and "writeContactContext(contactRecordStorageKey" in app_js
    )
    assert (
        "    }, true);\n  }\n\n  function preserveContactCompanyOnFormNavigation"
        in app_js
    )
    assert "clickedContactContextMatches" in main_py
    assert "20261215-agent-activation-admin-only-1" in contacts_html
    assert "20261215-agent-activation-admin-only-1" in detail_html
