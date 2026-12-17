"""Regression coverage for Contacts field compatibility and contract link cleanup."""

from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

import main


def make_session():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    main.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()


def test_contact_legacy_names_normalize_to_model_fields_and_serialize_back():
    db = make_session()
    try:
        customer = main.Customer(customer_name="Zinn Company", email="zinn@example.com")
        db.add(customer)
        db.flush()

        payload = main.normalize_contact_payload(
            {
                "customer_id": customer.customer_id,
                "contact_name": "  Myo Myo  ",
                "position": "  IT Manager  ",
                "contact_type": "Technical Contact",
                "phone": "+959123456789",
                "email": "MYO@EXAMPLE.COM",
            }
        )
        assert payload["fullname"] == "Myo Myo"
        assert payload["job_title"] == "IT Manager"
        assert payload["type"] == "Technical Contact"

        contact = main.Contact(**main.clean_payload("contacts", payload))
        db.add(contact)
        db.flush()
        result = main.serialize_row(db, "contacts", contact)
        assert result["fullname"] == "Myo Myo"
        assert result["contact_name"] == "Myo Myo"
        assert result["job_title"] == "IT Manager"
        assert result["position"] == "IT Manager"
        assert result["customer_name"] == "Zinn Company"
    finally:
        db.close()


def test_contact_name_is_required_when_a_name_is_submitted():
    try:
        main.normalize_contact_payload({"contact_name": "   "})
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 422
    else:
        raise AssertionError("A blank contact name should be rejected")


def test_support_plan_is_reusable_and_duplicate_project_links_are_repaired():
    db = make_session()
    try:
        mama = main.Customer(customer_name="Mama", email="mama@example.com")
        zinn = main.Customer(customer_name="Zinn", email="zinn@example.com")
        db.add_all([mama, zinn])
        db.flush()
        shared_plan = main.Plan(plan_name="Enterprise", plan_type="Enterprise")
        db.add(shared_plan)
        db.flush()
        project_one = main.Project(
            project_code="PRJ-ONE",
            project_name="Mama Project",
            customer_id=mama.customer_id,
            status="Active",
        )
        project_two = main.Project(
            project_code="PRJ-TWO",
            project_name="Zinn Project",
            customer_id=zinn.customer_id,
            status="Active",
        )
        db.add_all([project_one, project_two])
        db.flush()

        first = main.Contract(
            contract_code="CTR-ONE",
            contract_name="Mama Active Contract",
            customer_id=mama.customer_id,
            project_id=project_one.project_id,
            plan_id=shared_plan.plan_id,
            active=True,
        )
        second = main.Contract(
            contract_code="CTR-TWO",
            contract_name="Mama Second Contract",
            customer_id=mama.customer_id,
            project_id=project_one.project_id,
            plan_id=shared_plan.plan_id,
            active=True,
        )
        third = main.Contract(
            contract_code="CTR-THREE",
            contract_name="Zinn Contract",
            customer_id=zinn.customer_id,
            project_id=project_two.project_id,
            plan_id=shared_plan.plan_id,
            active=True,
        )
        db.add_all([first, second, third])
        db.flush()

        repaired = main.repair_legacy_contract_one_to_one_links(db)
        db.commit()

        assert repaired == {
            "project_id": [(second.contract_id, project_one.project_id)]
        }
        assert db.scalar(select(func.count(main.Contract.contract_id))) == 3
        assert first.project_id == project_one.project_id
        assert second.project_id is None
        assert third.project_id == project_two.project_id
        assert first.plan_id == second.plan_id == third.plan_id == shared_plan.plan_id
        assert first.active is True and second.active is True and third.active is True

        # A second startup pass is idempotent; shared Plan links remain unchanged.
        second_pass = main.repair_legacy_contract_one_to_one_links(db)
        assert second_pass == {"project_id": []}
        db.commit()

        main.ensure_contract_relationship_indexes(db.get_bind())
        index_names = {
            item["name"] for item in inspect(db.get_bind()).get_indexes("contracts")
        }
        assert "ux_contracts_project_id" in index_names
        assert "ux_contracts_customer_active" not in index_names
        assert "ux_contracts_plan_id" not in index_names

        # A Customer may hold multiple distinct active Contracts, and another
        # Customer may reuse the same Support Plan.
        another_mama_contract = main.Contract(
            contract_code="CTR-FOUR",
            contract_name="Mama Third Contract",
            customer_id=mama.customer_id,
            plan_id=shared_plan.plan_id,
            active=True,
        )
        another_customer = main.Customer(
            customer_name="Hla Hla", email="hlahla@example.com"
        )
        db.add(another_customer)
        db.flush()
        another_customer_contract = main.Contract(
            contract_code="CTR-FIVE",
            contract_name="Hla Hla Contract",
            customer_id=another_customer.customer_id,
            plan_id=shared_plan.plan_id,
            active=True,
        )
        db.add_all([another_mama_contract, another_customer_contract])
        db.commit()
        assert another_mama_contract.active is True
        assert another_customer_contract.plan_id == shared_plan.plan_id
    finally:
        db.close()


def test_resource_update_route_supports_both_put_and_patch():
    routes = [
        route
        for route in main.app.routes
        if getattr(route, "path", None) == "/api/{resource}/{item_id}"
    ]
    methods = set().union(*(getattr(route, "methods", set()) for route in routes))
    assert {"PUT", "PATCH"}.issubset(methods)


def make_request_with_cookies(cookie_header: bytes, path: str = "/projects"):
    return main.Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"cookie", cookie_header)],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8000),
        }
    )


def test_fastapi_server_renders_role_specific_sidebar_before_client_javascript():
    source = Path(main.BASE_DIR / "projects.html").read_text(encoding="utf-8")
    customer_request = make_request_with_cookies(
        b"gp_profile_email=customer%40example.com; gp_profile_name=Customer%20User"
    )
    customer_html = main.render_role_specific_sidebar(
        source, "customer", "projects", customer_request
    )
    assert "My Tickets" in customer_html
    assert "User Management" not in customer_html
    assert "Roles & Access" not in customer_html
    assert "customer@example.com" in customer_html
    assert "Loading account" not in customer_html
    assert 'href="projects.html" class="active" aria-current="page"' in customer_html

    agent_request = make_request_with_cookies(
        b"gp_profile_email=agent%40example.com; gp_profile_name=Agent"
    )
    agent_html = main.render_role_specific_sidebar(
        source, "agent", "projects", agent_request
    )
    assert "Contacts" in agent_html
    assert "User Management" not in agent_html
    assert 'href="projects.html" class="active" aria-current="page"' in agent_html


def test_ticket_tables_and_details_render_live_ticket_status():
    tickets_html = Path(main.BASE_DIR / "tickets.html").read_text(
        encoding="utf-8"
    )
    customer_tickets_html = Path(main.BASE_DIR / "my-tickets.html").read_text(
        encoding="utf-8"
    )
    ticket_detail_html = Path(main.BASE_DIR / "ticket-detail.html").read_text(
        encoding="utf-8"
    )
    customer_ticket_detail_html = Path(
        main.BASE_DIR / "user-ticket-detail.html"
    ).read_text(encoding="utf-8")
    app_js = Path(main.BASE_DIR / "js" / "app.js").read_text(
        encoding="utf-8"
    )

    # Both staff and customer ticket registers display the Status column.
    assert "<th>Status</th>" in tickets_html
    assert "<th>Status</th>" in customer_tickets_html

    # Staff can manage ticket status from the ticket detail form.
    assert "<label>Status</label>" in ticket_detail_html

    # Customer detail displays the actual status loaded from the API.
    assert "data-ticket-status" in customer_ticket_detail_html
    assert "data-ticket-status" in app_js

    # The shared renderer displays the live ticket status.
    assert "if (h.includes('status')) return badge(row.status);" in app_js

    # Do not mistakenly remove the business Status column.
    assert "Keep the ticket Status column" in app_js

    # Preserve existing role-access rules.
    assert "new Set(['customers', 'projects'" in app_js
    assert "!['tickets', 'users', 'customers'" in app_js


def test_contacts_directory_has_company_count_status_and_company_scoped_api():
    contacts_html = Path(main.BASE_DIR / "contacts.html").read_text(encoding="utf-8")
    app_js = Path(main.BASE_DIR / "js" / "app.js").read_text(encoding="utf-8")
    assert "CUSTOMER / COMPANY" in contacts_html
    assert "TOTAL CONTACTS" in contacts_html
    assert "STATUS" in contacts_html
    assert "function groupContactCompanies(companies)" in app_js
    assert "const linked = group.customer_ids.flatMap" in app_js
    assert "<td><strong>${linked.length}</strong></td>" in app_js
    assert "contacts.html?customer=" in app_js
    assert "customer_ids=${encodeURIComponent(selectedGroupIds.join(','))}" in app_js
    assert "contactAliasKeys" in app_js


def test_contact_list_and_detail_api_are_strictly_scoped_to_selected_company():
    from fastapi import HTTPException

    db = make_session()
    try:
        first = main.Customer(customer_name="Mama", email="mama@example.com")
        second = main.Customer(customer_name="Hla Hla", email="hlahla@example.com")
        empty_company = main.Customer(customer_name="Koko", email="koko@example.com")
        admin = main.User(
            fullname="Admin User",
            email="admin@example.com",
            password_hash=main.hash_password("Admin-Password-123"),
            role="admin",
        )
        db.add_all([first, second, empty_company, admin])
        db.flush()
        mama_contact = main.Contact(
            customer_id=first.customer_id,
            fullname="U Ba",
            job_title="Director",
            type="Primary",
            phone="09123456789",
            email="uba@example.com",
        )
        other_contact = main.Contact(
            customer_id=second.customer_id,
            fullname="Myo Myo",
            job_title="IT Manager",
            type="Technical",
            phone="09987654321",
            email="myo@example.com",
        )
        db.add_all([mama_contact, other_contact])
        db.flush()
        actor = {"role": "admin", "user_id": admin.user_id}
        request = make_request_with_cookies(b"", path="/api/contacts")

        rows = main.list_resource(
            "contacts",
            request,
            search="",
            action="",
            entity="",
            from_date="",
            to_date="",
            limit=None,
            offset=0,
            db=db,
            actor=actor,
            customer_id=first.customer_id,
            company_id=None,
        )
        assert [row["contact_id"] for row in rows] == [mama_contact.contact_id]
        assert rows[0]["fullname"] == "U Ba"

        # The company_id alias must enforce the same SQL-level company boundary.
        alias_rows = main.list_resource(
            "contacts",
            request,
            search="",
            action="",
            entity="",
            from_date="",
            to_date="",
            limit=None,
            offset=0,
            db=db,
            actor=actor,
            customer_id=None,
            company_id=second.customer_id,
        )
        assert [row["contact_id"] for row in alias_rows] == [other_contact.contact_id]

        detail = main.get_resource(
            "contacts",
            str(mama_contact.contact_id),
            db=db,
            actor=actor,
            customer_id=first.customer_id,
            company_id=None,
        )
        assert detail["fullname"] == "U Ba"
        try:
            main.get_resource(
                "contacts",
                str(mama_contact.contact_id),
                db=db,
                actor=actor,
                customer_id=second.customer_id,
                company_id=None,
            )
        except HTTPException as exc:
            assert exc.status_code == 404
        else:
            raise AssertionError("Contact detail leaked across Customer companies")

        assert main.serialize_row(db, "customers", first)["contacts_count"] == 1
        assert main.serialize_row(db, "customers", second)["contacts_count"] == 1
        assert main.serialize_row(db, "customers", empty_company)["contacts_count"] == 0
    finally:
        db.close()


def test_contact_put_updates_name_position_phone_and_email_in_database():
    db = make_session()
    try:
        customer = main.Customer(customer_name="Zinn Company", email="zinn@example.com")
        admin = main.User(
            fullname="Admin User",
            email="admin@example.com",
            password_hash=main.hash_password("Admin-Password-123"),
            role="admin",
        )
        db.add_all([customer, admin])
        db.flush()
        contact = main.Contact(
            customer_id=customer.customer_id,
            fullname="Old Contact",
            job_title="Old Position",
            phone="09123456789",
            email="old@example.com",
            type="Technical",
        )
        db.add(contact)
        db.commit()

        request = make_request_with_cookies(
            b"", path=f"/api/contacts/{contact.contact_id}"
        )
        request.scope["method"] = "PUT"
        updated = main.update_resource(
            "contacts",
            str(contact.contact_id),
            {
                "contact_name": "New Contact",
                "position": "IT Manager",
                "phone": "+95976543210",
                "email": "new@example.com",
            },
            request,
            main.BackgroundTasks(),
            db,
            {"role": "admin", "user_id": admin.user_id},
        )
        db.refresh(contact)
        assert contact.fullname == "New Contact"
        assert contact.job_title == "IT Manager"
        assert contact.phone == "+95976543210"
        assert contact.email == "new@example.com"
        assert updated["contact_name"] == "New Contact"
        assert updated["position"] == "IT Manager"
    finally:
        db.close()


def test_admin_sidebar_is_marked_server_ready_without_rebuilding_admin_links():
    source = Path(main.BASE_DIR / "projects.html").read_text(encoding="utf-8")
    request = make_request_with_cookies(
        b"gp_profile_email=admin%40example.com; gp_profile_name=Admin%20User"
    )
    admin_html = main.render_role_specific_sidebar(source, "admin", "projects", request)
    assert 'data-gp-server-role="admin"' in admin_html
    assert 'data-gp-cached-role="admin"' in admin_html
    assert 'href="users.html"' in admin_html
    assert "User Management" in admin_html
    assert "admin@example.com" in admin_html
    assert "Loading account" not in admin_html


def test_support_team_column_is_only_rendered_for_agents_tab():
    users_html = Path(main.BASE_DIR / "users.html").read_text(encoding="utf-8")
    app_js = Path(main.BASE_DIR / "js" / "app.js").read_text(encoding="utf-8")
    # No static Team header can flash on the initial Administrators tab.
    assert "SUPPORT TEAM" not in users_html
    assert "function syncUserSupportTeamColumn" in app_js
    assert "if (activeRole === 'agent')" in app_js
    assert "} else if (teamHeader) {" in app_js
    assert "teamHeader.remove()" in app_js
