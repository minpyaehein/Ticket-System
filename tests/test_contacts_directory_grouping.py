"""Regression tests for company-grouped Contacts directory behavior."""

from pathlib import Path

import pytest
from fastapi import HTTPException
from test_contact_and_contract_migrations import make_request_with_cookies, make_session

import main


def test_contacts_directory_groups_duplicate_company_names_and_uses_numeric_count():
    contacts_page = Path(main.BASE_DIR / "contacts.html").read_text(encoding="utf-8")
    app_js = Path(main.BASE_DIR / "js" / "app.js").read_text(encoding="utf-8")

    assert "CUSTOMER / COMPANY" in contacts_page
    assert "TOTAL CONTACTS" in contacts_page
    assert "function groupContactCompanies(companies)" in app_js
    assert "normalizeContactCompanyName(company.customer_name)" in app_js
    assert "const linked = group.customer_ids.flatMap" in app_js
    assert "<td><strong>${linked.length}</strong></td>" in app_js
    # The directory action string intentionally contains only View and the
    # customer-level lifecycle toggle; no company Edit action is rendered.
    company_action_block = app_js.split("companyGroups.forEach(group => {", 1)[1].split(
        "if (!companyGroups.length)", 1
    )[0]
    assert "actionLink(companyHref, 'View'" in company_action_block
    assert "customerGroupToggleAction" in company_action_block
    assert "actionLink(companyHref, 'Edit'" not in company_action_block


def test_multi_customer_ids_only_return_contacts_for_one_same_name_company_group():
    db = make_session()
    try:
        zinn_one = main.Customer(customer_name="Zinn", email="zinn1@example.com")
        zinn_two = main.Customer(customer_name="  zINN  ", email="zinn2@example.com")
        mama = main.Customer(customer_name="Mama", email="mama@example.com")
        admin = main.User(
            fullname="Admin User",
            email="admin@example.com",
            password_hash=main.hash_password("Admin-Password-123"),
            role="admin",
        )
        db.add_all([zinn_one, zinn_two, mama, admin])
        db.flush()
        first_contact = main.Contact(
            customer_id=zinn_one.customer_id,
            fullname="Mg Mg",
            job_title="Director",
            type="Primary",
        )
        second_contact = main.Contact(
            customer_id=zinn_two.customer_id,
            fullname="U Ba",
            job_title="IT Manager",
            type="Technical",
        )
        unrelated_contact = main.Contact(
            customer_id=mama.customer_id,
            fullname="Myo Myo",
            job_title="Accountant",
            type="Finance",
        )
        db.add_all([first_contact, second_contact, unrelated_contact])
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
            customer_id=zinn_one.customer_id,
            company_id=None,
            customer_ids=f"{zinn_one.customer_id},{zinn_two.customer_id}",
        )
        assert {row["contact_id"] for row in rows} == {
            first_contact.contact_id,
            second_contact.contact_id,
        }
        assert len(rows) == 2

        # Detail requests accept either member of the same-name group, but
        # never allow an unrelated company ID into the group.
        detail = main.get_resource(
            "contacts",
            str(second_contact.contact_id),
            db=db,
            actor=actor,
            customer_id=zinn_one.customer_id,
            company_id=None,
            customer_ids=f"{zinn_one.customer_id},{zinn_two.customer_id}",
        )
        assert detail["fullname"] == "U Ba"

        with pytest.raises(HTTPException) as cross_company:
            main.list_resource(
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
                customer_id=zinn_one.customer_id,
                company_id=None,
                customer_ids=f"{zinn_one.customer_id},{mama.customer_id}",
            )
        assert cross_company.value.status_code == 422

        with pytest.raises(HTTPException) as detail_leak:
            main.get_resource(
                "contacts",
                str(unrelated_contact.contact_id),
                db=db,
                actor=actor,
                customer_id=zinn_one.customer_id,
                company_id=None,
                customer_ids=f"{zinn_one.customer_id},{zinn_two.customer_id}",
            )
        assert detail_leak.value.status_code == 404
    finally:
        db.close()


def test_customer_group_toggle_updates_all_duplicate_company_rows_and_linked_users():
    db = make_session()
    try:
        first = main.Customer(
            customer_name="Zinn", email="zinn-a@example.com", active=True
        )
        second = main.Customer(
            customer_name=" zinn ", email="zinn-b@example.com", active=True
        )
        db.add_all([first, second])
        db.flush()
        user_one = main.User(
            fullname="Zinn User A",
            email="user-a@example.com",
            password_hash=main.hash_password("Customer-Password-123"),
            role="customer",
            customer_id=first.customer_id,
            active=True,
        )
        user_two = main.User(
            fullname="Zinn User B",
            email="user-b@example.com",
            password_hash=main.hash_password("Customer-Password-123"),
            role="customer",
            customer_id=second.customer_id,
            active=True,
        )
        admin = main.User(
            fullname="Admin User",
            email="admin@example.com",
            password_hash=main.hash_password("Admin-Password-123"),
            role="admin",
        )
        db.add_all([user_one, user_two, admin])
        db.flush()

        request = make_request_with_cookies(
            b"", path="/api/customers/toggle-group-active"
        )
        result = main.toggle_customer_group_active(
            request,
            customer_ids=f"{first.customer_id},{second.customer_id}",
            db=db,
            actor={"role": "admin", "user_id": admin.user_id},
        )
        db.refresh(first)
        db.refresh(second)
        db.refresh(user_one)
        db.refresh(user_two)
        assert result["active"] is False
        assert first.active is False and second.active is False
        assert user_one.active is False and user_two.active is False

        # A mixed or inactive group presents Activate; toggling again reactivates all.
        main.toggle_customer_group_active(
            request,
            customer_ids=f"{first.customer_id},{second.customer_id}",
            db=db,
            actor={"role": "admin", "user_id": admin.user_id},
        )
        db.refresh(first)
        db.refresh(second)
        assert first.active is True and second.active is True
    finally:
        db.close()


def test_agents_can_update_contact_details_but_cannot_reassign_company_or_create_contacts():
    db = make_session()
    try:
        first = main.Customer(customer_name="Zinn", email="zinn@example.com")
        second = main.Customer(customer_name="Mama", email="mama@example.com")
        agent = main.User(
            fullname="Agent User",
            email="agent@example.com",
            password_hash=main.hash_password("Agent-Password-123"),
            role="agent",
        )
        db.add_all([first, second, agent])
        db.flush()
        contact = main.Contact(
            customer_id=first.customer_id,
            fullname="Old Name",
            job_title="Old Position",
            email="old@example.com",
            phone="09123456789",
            type="Primary",
        )
        db.add(contact)
        db.commit()

        main.check_resource_access("contacts", {"role": "agent"}, "update")
        with pytest.raises(HTTPException) as create_denied:
            main.check_resource_access("contacts", {"role": "agent"}, "create")
        assert create_denied.value.status_code == 403

        request = make_request_with_cookies(
            b"", path=f"/api/contacts/{contact.contact_id}"
        )
        request.scope["method"] = "PATCH"
        updated = main.update_resource(
            "contacts",
            str(contact.contact_id),
            {
                "contact_name": "New Name",
                "position": "IT Manager",
                "phone": "09999999999",
                "email": "new@example.com",
            },
            request,
            main.BackgroundTasks(),
            db,
            {"role": "agent", "user_id": agent.user_id},
        )
        db.refresh(contact)
        assert contact.fullname == "New Name"
        assert contact.job_title == "IT Manager"
        assert contact.phone == "09999999999"
        assert contact.email == "new@example.com"
        assert updated["customer_id"] == first.customer_id

        request.scope["method"] = "PATCH"
        with pytest.raises(HTTPException) as reassign_denied:
            main.update_resource(
                "contacts",
                str(contact.contact_id),
                {"customer_id": second.customer_id},
                request,
                main.BackgroundTasks(),
                db,
                {"role": "agent", "user_id": agent.user_id},
            )
        assert reassign_denied.value.status_code == 403
    finally:
        db.close()
