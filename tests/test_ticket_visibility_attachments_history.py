from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from test_contact_and_contract_migrations import make_request_with_cookies, make_session

import main


def _ticket(db, customer, **kwargs):
    ticket = main.Ticket(
        customer_id=customer.customer_id,
        subject=kwargs.pop("subject", "Test ticket"),
        status="Open",
        **kwargs,
    )
    db.add(ticket)
    db.flush()
    return ticket


def test_ticket_list_defaults_to_fourteen_days_and_explicit_dates_search_history():
    db = make_session()
    try:
        customer = main.Customer(
            customer_name="Test Customer", email="ticket-window@example.com"
        )
        admin = main.User(
            fullname="Admin User",
            email="ticket-window-admin@example.com",
            password_hash=main.hash_password("Admin-Password-123"),
            role="admin",
        )
        db.add_all([customer, admin])
        db.flush()
        recent = _ticket(db, customer, created_at=datetime.utcnow() - timedelta(days=2))
        old = _ticket(db, customer, created_at=datetime.utcnow() - timedelta(days=30))
        db.commit()
        actor = {"role": "admin", "user_id": admin.user_id}
        request = make_request_with_cookies(b"", path="/api/tickets")

        default_rows = main.list_resource(
            "tickets",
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
            company_id=None,
            customer_ids=None,
            customer=None,
        )
        assert {row["ticket_id"] for row in default_rows} == {recent.ticket_id}

        historical_rows = main.list_resource(
            "tickets",
            request,
            search="",
            action="",
            entity="",
            from_date=(datetime.utcnow() - timedelta(days=31)).date().isoformat(),
            to_date=(datetime.utcnow() - timedelta(days=29)).date().isoformat(),
            limit=None,
            offset=0,
            db=db,
            actor=actor,
            customer_id=None,
            company_id=None,
            customer_ids=None,
            customer=None,
        )
        assert {row["ticket_id"] for row in historical_rows} == {old.ticket_id}
    finally:
        db.close()


def test_note_photo_references_are_limited_to_ten_images():
    ten_photos = "\n".join(
        f"/api/ticket-attachments/{i:032x}_photo{i}.jpg" for i in range(10)
    )
    main._validate_note_photo_references(ten_photos)
    eleven_photos = (
        ten_photos
        + "\n/api/ticket-attachments/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa_photo11.jpg"
    )
    with pytest.raises(HTTPException) as too_many:
        main._validate_note_photo_references(eleven_photos)
    assert too_many.value.status_code == 422
    with pytest.raises(HTTPException) as non_photo:
        main._validate_note_photo_references(
            "/api/ticket-attachments/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa_document.pdf"
        )
    assert non_photo.value.status_code == 422


def test_ticket_photo_limit_counts_ticket_attachments_and_all_notes_together():
    db = make_session()
    try:
        customer = main.Customer(
            customer_name="Photo Limit Customer", email="photo-limit@example.com"
        )
        user = main.User(
            fullname="Photo Limit User",
            email="photo-limit-user@example.com",
            password_hash=main.hash_password("Photo-Limit-Password-123"),
            role="admin",
        )
        db.add_all([customer, user])
        db.flush()
        ticket = _ticket(
            db,
            customer,
            attachment_reference="\n".join(
                f"/api/ticket-attachments/{i:032x}_ticket{i}.jpg" for i in range(6)
            ),
        )
        first_note = main.TicketReply(
            ticket_id=ticket.ticket_id,
            user_id=user.user_id,
            body="Public note",
            is_internal=False,
            attachment_reference="\n".join(
                f"/api/ticket-attachments/{i + 20:032x}_public{i}.jpg" for i in range(2)
            ),
        )
        second_note = main.TicketReply(
            ticket_id=ticket.ticket_id,
            user_id=user.user_id,
            body="Internal note",
            is_internal=True,
            attachment_reference="\n".join(
                f"/api/ticket-attachments/{i + 40:032x}_internal{i}.jpg"
                for i in range(2)
            ),
        )
        db.add_all([first_note, second_note])
        db.flush()

        # Six ticket photos plus four photos across two notes is valid.
        assert len(main._validate_ticket_photo_limit(db, ticket)) == 10

        # The total must remain limited even when the next photo is added
        # through a note rather than the ticket's original form.
        extra_photo = "/api/ticket-attachments/" + "a" * 32 + "_internal-extra.jpg"
        db.flush()
        with pytest.raises(HTTPException) as too_many:
            main._validate_ticket_photo_limit(
                db, ticket, additional_references=extra_photo
            )
        assert too_many.value.status_code == 422
        assert "per ticket in total" in too_many.value.detail

        # Existing legacy tickets that already exceed the new cap can still
        # receive text-only notes and be edited without adding more photos.
        second_note.attachment_reference += f"\n{extra_photo}"
        db.flush()
        assert len(main._validate_ticket_photo_limit(db, ticket)) == 11
        with pytest.raises(HTTPException):
            main._validate_ticket_photo_limit(
                db,
                ticket,
                additional_references="/api/ticket-attachments/"
                + "b" * 32
                + "_new.jpg",
            )
    finally:
        db.close()


def test_upload_endpoint_reserves_the_last_ticket_photo_slot(tmp_path, monkeypatch):
    db = make_session()
    try:
        customer = main.Customer(
            customer_name="Staged Photo Customer", email="staged-photo@example.com"
        )
        db.add(customer)
        db.flush()
        ticket = _ticket(
            db,
            customer,
            attachment_reference="\n".join(
                f"/api/ticket-attachments/{i:032x}_saved{i}.jpg" for i in range(9)
            ),
        )
        metadata_dir = tmp_path / "private-metadata"
        metadata_dir.mkdir(parents=True)
        monkeypatch.setattr(main, "TICKET_ATTACHMENT_METADATA_DIR", metadata_dir)
        staged_name = "a" * 32 + "_already-uploaded.jpg"
        (metadata_dir / f"{staged_name}.json").write_text(
            main.json.dumps(
                {
                    "ticket_id": ticket.ticket_id,
                    "stored_name": staged_name,
                    "uploaded_at": main.datetime.now(main.UTC).isoformat(),
                }
            ),
            encoding="utf-8",
        )

        payload = main.TicketAttachmentUpload(
            filename="one-more.jpg",
            content_type="image/jpeg",
            content_base64="eA==",
            ticket_id=str(ticket.ticket_id),
        )
        with pytest.raises(HTTPException) as too_many:
            main.upload_ticket_attachment(
                payload, db=db, actor={"role": "admin", "user_id": 1}
            )
        assert too_many.value.status_code == 422
        assert "per ticket in total" in too_many.value.detail
    finally:
        db.close()


def test_ticket_and_public_note_photos_are_inline_for_all_three_related_roles(
    tmp_path, monkeypatch
):
    db = make_session()
    try:
        customer = main.Customer(
            customer_name="Shared Photo Customer", email="shared-photo@example.com"
        )
        customer_user = main.User(
            fullname="Shared Photo Customer User",
            email="shared-photo-customer@example.com",
            password_hash=main.hash_password("Shared-Photo-Password-123"),
            role="customer",
        )
        agent_user = main.User(
            fullname="Assigned Photo Agent",
            email="shared-photo-agent@example.com",
            password_hash=main.hash_password("Shared-Photo-Password-456"),
            role="agent",
        )
        admin_user = main.User(
            fullname="Shared Photo Admin",
            email="shared-photo-admin@example.com",
            password_hash=main.hash_password("Shared-Photo-Password-789"),
            role="admin",
        )
        db.add_all([customer, customer_user, agent_user, admin_user])
        db.flush()
        customer_user.customer_id = customer.customer_id
        ticket_photo = "c" * 32 + "_ticket.jpg"
        public_photo = "d" * 32 + "_public.jpg"
        internal_photo = "e" * 32 + "_internal.jpg"
        ticket = _ticket(
            db,
            customer,
            assigned=agent_user.fullname,
            attachment_reference=f"/api/ticket-attachments/{ticket_photo}",
        )
        db.add_all(
            [
                main.TicketReply(
                    ticket_id=ticket.ticket_id,
                    user_id=admin_user.user_id,
                    body="Public photo",
                    is_internal=False,
                    attachment_reference=f"/api/ticket-attachments/{public_photo}",
                ),
                main.TicketReply(
                    ticket_id=ticket.ticket_id,
                    user_id=agent_user.user_id,
                    body="Internal photo",
                    is_internal=True,
                    attachment_reference=f"/api/ticket-attachments/{internal_photo}",
                ),
            ]
        )
        db.commit()

        monkeypatch.setattr(main, "BASE_DIR", tmp_path)
        upload_dir = tmp_path / ".private_uploads" / "tickets"
        upload_dir.mkdir(parents=True)
        for filename in (ticket_photo, public_photo, internal_photo):
            (upload_dir / filename).write_bytes(b"image-bytes")

        actors = [
            {"role": "admin", "user_id": admin_user.user_id},
            {"role": "agent", "user_id": agent_user.user_id},
            {"role": "customer", "user_id": customer_user.user_id},
        ]
        for actor in actors:
            ticket_response = main.download_ticket_attachment(
                ticket_photo, db=db, actor=actor
            )
            public_response = main.download_ticket_attachment(
                public_photo, db=db, actor=actor
            )
            assert "inline" in ticket_response.headers["content-disposition"]
            assert "inline" in public_response.headers["content-disposition"]

        # Internal-note photos remain staff-only, matching the established
        # privacy rule for internal notes.
        for actor in actors[:2]:
            internal_response = main.download_ticket_attachment(
                internal_photo, db=db, actor=actor
            )
            assert "inline" in internal_response.headers["content-disposition"]
        with pytest.raises(HTTPException) as customer_denied:
            main.download_ticket_attachment(internal_photo, db=db, actor=actors[2])
        assert customer_denied.value.status_code == 403
    finally:
        db.close()


def test_customer_reply_and_history_hide_internal_note_attachments_and_logs():
    db = make_session()
    try:
        customer = main.Customer(
            customer_name="Reply Customer", email="reply-customer@example.com"
        )
        customer_user = main.User(
            fullname="Customer User",
            email="reply-user@example.com",
            password_hash=main.hash_password("Customer-Password-123"),
            role="customer",
        )
        db.add_all([customer, customer_user])
        db.flush()
        customer_user.customer_id = customer.customer_id
        ticket = _ticket(db, customer)
        public_url = (
            "/api/ticket-attachments/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa_public.jpg"
        )
        internal_url = (
            "/api/ticket-attachments/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb_internal.jpg"
        )
        db.add_all(
            [
                main.TicketReply(
                    ticket_id=ticket.ticket_id,
                    user_id=customer_user.user_id,
                    body="Public",
                    is_internal=False,
                    attachment_reference=public_url,
                ),
                main.TicketReply(
                    ticket_id=ticket.ticket_id,
                    user_id=customer_user.user_id,
                    body="Internal",
                    is_internal=True,
                    attachment_reference=internal_url,
                ),
                main.AuditLog(
                    user_id=customer_user.user_id,
                    user_name="Customer User",
                    actor_role="customer",
                    action="REPLY",
                    module="Tickets",
                    entity_id=str(ticket.ticket_id),
                    details="Public reply",
                ),
                main.AuditLog(
                    user_id=customer_user.user_id,
                    user_name="Agent User",
                    actor_role="agent",
                    action="INTERNAL_NOTE",
                    module="Tickets",
                    entity_id=str(ticket.ticket_id),
                    details="Internal note added",
                ),
            ]
        )
        db.commit()
        actor = {"role": "customer", "user_id": customer_user.user_id}
        replies = main.list_ticket_replies(ticket.ticket_id, db=db, actor=actor)
        assert len(replies) == 1
        assert replies[0]["attachment_reference"] == public_url
        history = main.get_ticket_history(ticket.ticket_id, db=db, actor=actor)
        assert all(item["action"] != "INTERNAL_NOTE" for item in history["items"])
    finally:
        db.close()


def test_project_edit_preserves_unchanged_historical_start_and_end_dates():
    db = make_session()
    try:
        customer = main.Customer(
            customer_name="Date Customer", email="date-customer@example.com"
        )
        db.add(customer)
        db.flush()
        project = main.Project(
            customer_id=customer.customer_id,
            project_name="Legacy Project",
            start_date=datetime(2024, 1, 1).date(),
            end_date=datetime(2024, 12, 31).date(),
        )
        db.add(project)
        db.flush()

        # Editing an unrelated field sends the same existing dates and must not
        # force them to today or reject their historical values.
        main.validate_record_dates(
            "projects",
            {"start_date": project.start_date, "end_date": project.end_date},
            project,
        )
        with pytest.raises(HTTPException):
            main.validate_record_dates(
                "projects",
                {
                    "start_date": datetime(2023, 1, 1).date(),
                    "end_date": project.end_date,
                },
                project,
            )
    finally:
        db.close()
