from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.models import Application, ApplicationActivity, BotMessage, Job, utcnow
from app.profiles.context import ProfileContext, activate_profile
from app.profiles.scope import SHARED_INCLUDE_JOB_KEY, validate_scope
from app.scrapers.base import JobPosting
from app.services.bot_config import apply_config, validate_config
from app.services.jobs import list_jobs
from app.services.search import import_posting
from app.telegram.client import TelegramClient, TelegramError
from app.telegram.controller import BotController
from app.telegram.delivery import (
    deliver_one,
    prepare_message,
    queue_notifications,
    recover_delivery,
)
from app.telegram.views import job_card


def incoming(number: int, text: str = "/start", *, user: int = 42, chat_type="private"):
    return {
        "update_id": number,
        "message": {
            "from": {"id": user},
            "chat": {"id": user, "type": chat_type},
            "text": text,
        },
    }


def callback(number: int, data: str, *, user: int = 42):
    return {
        "update_id": number,
        "callback_query": {
            "id": str(number),
            "from": {"id": user},
            "data": data,
            "message": {"message_id": 500, "chat": {"id": 42, "type": "private"}},
        },
    }


@pytest.fixture
def controller():
    return BotController(42, validate_config({"minimum_score": 0, "page_size": 2}))


@pytest.fixture
def job(session):
    item = Job(
        title="Finance Intern",
        company="Example",
        source="Test",
        location="Kraków",
        canonical_url="https://example.com/telegram",
        original_url="https://example.com/telegram",
        job_hash="telegram",
        match_score=80,
    )
    session.add(item)
    session.commit()
    return item


def test_authorization_checks_sender_and_private_chat(session, controller, job):
    controller.handle(session, incoming(1, f"/note {job.id} stolen", user=43))
    controller.handle(session, incoming(2, "/start", chat_type="group"))
    controller.handle(session, callback(3, f"apply:{job.id}", user=43))
    forged = incoming(4, f"/note {job.id} forged")
    forged["message"]["chat"]["id"] = 99
    controller.handle(session, forged)
    assert job.application is None
    assert session.scalar(select(func.count(BotMessage.id))) == 0
    assert controller.state(session, "offset") == 5


def test_2027_internships_menu_command_and_refresh(session, controller, job):
    job.title = "Finance Internship 2027"
    session.commit()
    menu = controller.dispatch(session, incoming(1))[0]["reply_markup"]["inline_keyboard"]
    internship_button = next(
        button for row in menu for button in row if button["text"] == "Staże 2027"
    )
    results = controller.dispatch(session, callback(2, internship_button["callback_data"]))

    assert results == controller.dispatch(session, incoming(3, "/staze2027"))
    assert results[0]["text"].startswith("<b>Staże 2027</b> · 1")
    assert "Finance Internship 2027" in results[1]["text"]

    refresh = results[0]["reply_markup"]["inline_keyboard"][0][0]
    controller.dispatch(session, callback(4, refresh["callback_data"]))
    assert controller.state(session, "search_requested") is True


def test_more_offers_shows_lower_scores_without_queuing_alerts(session, job):
    controller = BotController(42, validate_config({"minimum_score": 60}))
    job.match_score = 45
    started_at = job.date_discovered - timedelta(days=1)
    controller.set_state(session, "started_at", started_at.isoformat())
    session.commit()
    menu = controller.dispatch(session, incoming(1))[0]["reply_markup"]["inline_keyboard"]
    more = next(button for row in menu for button in row if button["text"] == "Więcej ofert")

    results = controller.dispatch(session, callback(2, more["callback_data"]))

    assert results == controller.dispatch(session, incoming(3, "/wiecej"))
    assert "45/100" in results[0]["text"]
    assert job.title in results[1]["text"]
    assert len(controller.dispatch(session, incoming(4, "/all"))) == 1
    queue_notifications(session, controller, utcnow())
    assert session.scalar(select(func.count(BotMessage.id))) == 0


def test_more_offer_filters_keep_the_selection_across_pages(session, job):
    controller = BotController(42, validate_config({"minimum_score": 60, "page_size": 1}))
    job.match_score = 50
    extras = [
        ("Data Analyst Intern", "On-site", []),
        ("Analytics Intern", "On-site", ["Data Analytics"]),
        ("Operations Intern", "Hybrid", []),
    ]
    for index, (title, mode, categories) in enumerate(extras):
        url = f"https://example.com/filtered/{index}"
        session.add(
            Job(
                title=title,
                company="Example",
                source="Test",
                original_url=url,
                canonical_url=url,
                job_hash=f"filter-{index}",
                remote_type=mode,
                categories=categories,
                match_score=50,
            )
        )
    session.commit()

    first = controller.callback(session, "list:more:data:1")
    next_page = first[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    second = controller.callback(session, next_page)
    assert next_page == "list:more:data:2"
    assert {page[1]["text"].splitlines()[0] for page in (first, second)} == {
        "<b>Data Analyst Intern</b>",
        "<b>Analytics Intern</b>",
    }
    assert "Finance Intern" in controller.callback(session, "list:more:finance:1")[1]["text"]
    assert "Operations Intern" in controller.callback(session, "list:more:hybrid:1")[1]["text"]


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("/new", "Brak nowych ofert z ostatnich 7 dni."),
        ("/staze2027", "Brak aktywnych ofert stażu na 2027 rok."),
        ("/saved", "Brak zapisanych ofert."),
        ("/find <Finance>", "Brak ofert pasujących do zapytania."),
    ],
)
def test_empty_lists_explain_why_no_cards_appear(session, controller, command, message):
    [header] = controller.dispatch(session, incoming(1, command))

    assert header["text"].endswith(f"\n\n{message}")
    assert "Strona" not in header["text"]
    if command.startswith("/find"):
        assert "<i>&lt;Finance&gt;</i>" in header["text"]


def test_replayed_updates_and_repeated_buttons_are_idempotent(session, controller, job):
    controller.handle(session, callback(1, f"apply:{job.id}"))
    events = session.scalar(select(func.count(ApplicationActivity.id)))
    controller.handle(session, callback(1, f"apply:{job.id}"))
    controller.handle(session, callback(2, f"apply:{job.id}"))
    assert job.application.status == "Applied"
    assert session.scalar(select(func.count(ApplicationActivity.id))) == events
    assert session.scalar(select(func.count(BotMessage.id))) == 2
    controller.handle(session, callback(3, f"ignore:{job.id}"))
    controller.handle(session, callback(4, f"ignore:{job.id}"))
    assert job.ignored
    assert (
        session.scalar(
            select(BotMessage).where(BotMessage.dedup_key.endswith(":update:1:0"))
        ).method
        == "editMessageText"
    )


def test_failed_response_queue_rolls_back_action_and_cursor(session, controller, job, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("database write interrupted")

    with monkeypatch.context() as context:
        context.setattr(controller, "queue", fail)
        with pytest.raises(RuntimeError):
            controller.handle(session, callback(1, f"apply:{job.id}"))
        session.rollback()
    session.expire_all()
    assert job.application is None
    assert controller.state(session, "offset", 0) == 0
    controller.handle(session, callback(1, f"apply:{job.id}"))
    assert job.application.status == "Applied"


def test_invalid_input_is_acknowledged_without_partial_changes(session, controller, job):
    controller.handle(session, incoming(1, f"/date {job.id} 2026-99-99"))
    controller.handle(session, callback(2, f"status:{job.id}:-1"))
    assert job.application is None
    assert controller.state(session, "offset") == 3
    assert session.scalar(select(func.count(BotMessage.id))) == 2


def test_notes_dates_cv_and_legacy_status_work_through_commands(session, controller, job):
    controller.handle(session, incoming(1, f"/note {job.id} Rozmowa jutro"))
    controller.handle(session, incoming(2, f"/date {job.id} 2026-12-01"))
    controller.handle(session, incoming(3, f"/cv {job.id} Finance v2"))
    controller.handle(session, callback(4, f"status:{job.id}:2"))
    assert job.application.status == "Applied"
    assert job.application.notes == "Rozmowa jutro"
    assert job.application.next_action_date == date(2026, 12, 1)
    assert job.application.cv_version == "Finance v2"
    controller.handle(session, incoming(5, f"/date {job.id} -"))
    assert job.application.next_action_date is None
    controller.handle(session, incoming(6, f"/note {job.id} -"))
    assert job.application.notes == ""


def test_search_pagination_and_escaping(session, controller, job):
    job.title = "<Finance Intern & Research>"
    for number in range(5):
        session.add(
            Job(
                title=f"Finance Intern {number}",
                company="Example",
                source="Test",
                original_url=f"https://example.com/{number}",
                canonical_url=f"https://example.com/{number}",
                job_hash=str(number),
            )
        )
    session.commit()
    controller.handle(session, incoming(1, "/find Finance"))
    controller.handle(session, callback(2, "list:find:2"))
    replies = session.scalars(
        select(BotMessage).where(BotMessage.dedup_key.contains(":update:2:"))
    ).all()
    assert "Strona 2/3" in replies[0].payload["text"]
    assert "Finance" in replies[0].payload["text"]
    assert len(replies) == 4
    assert "&lt;Finance Intern &amp; Research&gt;" in job_card(job)["text"]
    assert "<Finance" not in job_card(job)["text"]


def test_notifications_survive_restart_without_requeuing_old_jobs(session, controller, job):
    controller.set_state(session, "started_at", (utcnow() - timedelta(days=1)).isoformat())
    queue_notifications(session, controller, utcnow())
    assert session.scalar(select(func.count(BotMessage.id))) == 1
    message = session.scalar(select(BotMessage))
    message.status = "sent"
    session.commit()
    restarted = BotController(42, controller.config)
    queue_notifications(session, restarted, utcnow())
    assert session.scalar(select(func.count(BotMessage.id))) == 1
    # Existing database entries are available in lists without a first-start notification flood.
    old = Job(
        title="Old Intern",
        source="Test",
        company="Old",
        original_url="https://example.com/old",
        canonical_url="https://example.com/old",
        job_hash="old",
        date_discovered=utcnow() - timedelta(days=30),
    )
    session.add(old)
    session.commit()
    queue_notifications(session, restarted, utcnow())
    assert session.scalar(select(func.count(BotMessage.id))) == 1


def test_pause_and_changed_offer_cancel_stale_delivery(session, controller, job):
    controller.set_state(session, "started_at", (utcnow() - timedelta(days=1)).isoformat())
    queue_notifications(session, controller, utcnow())
    controller.set_state(session, "paused", True)
    session.commit()
    assert prepare_message(session, controller) is None
    controller.set_state(session, "paused", False)
    job.ignored = True
    session.commit()
    assert prepare_message(session, controller) is None
    assert session.scalar(select(BotMessage)).status == "cancelled"


def test_stale_publication_stays_out_of_search_and_cancels_queued_alert(session, controller, job):
    now = utcnow()
    today = controller.today()
    controller.set_state(session, "started_at", (now - timedelta(days=1)).isoformat())
    job.date_posted = today - timedelta(days=8)
    queue_notifications(session, controller, now)
    assert session.scalar(select(BotMessage)) is None
    for command in ("/wiecej", "/find Finance"):
        assert len(controller.dispatch(session, incoming(1, command))) == 1

    job.date_posted = today - timedelta(days=7)
    queue_notifications(session, controller, now)
    assert session.scalar(select(func.count(BotMessage.id))) == 1

    job.date_posted = today - timedelta(days=8)
    session.commit()
    assert prepare_message(session, controller) is None
    assert session.scalar(select(BotMessage)).status == "cancelled"


def test_language_filter_refreshes_existing_offers_and_queued_alerts(session, controller, job):
    job.title = "Financial Analyst Intern with French"
    controller.set_state(session, "started_at", (utcnow() - timedelta(days=1)).isoformat())
    queue_notifications(session, controller, utcnow())
    assert session.scalar(select(func.count(BotMessage.id))) == 1

    apply_config(session, {"profile": {"languages": ["Polish", "English"]}})
    session.commit()
    assert len(controller.dispatch(session, incoming(1, "/wiecej"))) == 1
    assert prepare_message(session, controller) is None
    assert session.scalar(select(BotMessage)).status == "cancelled"

    apply_config(session, {"profile": {"languages": ["Polish", "English", "French"]}})
    session.commit()
    results = controller.dispatch(session, incoming(2, "/wiecej"))
    assert len(results) == 2 and job.title in results[1]["text"]


def test_explicit_shared_offer_appears_and_alerts_once(session, job, tmp_path):
    controller = BotController(42, validate_config({"minimum_score": 60}))
    controller.set_state(session, "started_at", (utcnow() - timedelta(days=1)).isoformat())
    job.title = "Junior Data Analyst"
    job.match_score = 42
    job.raw_payload = {SHARED_INCLUDE_JOB_KEY: True}
    imported, _ = import_posting(
        session,
        JobPosting(
            title="Other Junior Analyst",
            company="Other",
            source="Test",
            source_job_id=None,
            url="https://example.com/other",
            location="Kraków",
            raw_payload={SHARED_INCLUDE_JOB_KEY: True},
        ),
    )
    session.commit()
    assert SHARED_INCLUDE_JOB_KEY not in imported.raw_payload
    assert list_jobs(session, "new", minimum_score=60)[0] == [job]
    private = ProfileContext("private", tmp_path, None, None, validate_scope({}))
    with activate_profile(private):
        assert list_jobs(session, "new", minimum_score=60)[0] == []
        queue_notifications(session, controller, utcnow())
    assert session.scalar(select(BotMessage)) is None
    queue_notifications(session, controller, utcnow())
    message = prepare_message(session, controller)
    assert message is not None and message.dedup_key.endswith(f":job:{job.id}")
    assert "42/100" in message.payload["text"]
    message.status = "sent"
    session.commit()
    queue_notifications(session, controller, utcnow())
    assert session.scalar(select(func.count(BotMessage.id))) == 1
    job.application_deadline = controller.today() - timedelta(days=1)
    session.commit()
    assert list_jobs(session, "all", minimum_score=60)[0] == []


def test_reminders_use_warsaw_day_and_skip_closed_processes(session, controller, job):
    now = datetime(2026, 11, 11, 9, 30)
    controller.set_state(session, "started_at", now.isoformat())
    session.add(Application(job=job, status="Applied", next_action_date=date(2026, 11, 11)))
    session.commit()
    queue_notifications(session, controller, now)
    queue_notifications(session, controller, now)
    assert session.scalar(select(func.count(BotMessage.id))) == 1
    message = session.scalar(select(BotMessage))
    assert ":reminder:" in message.dedup_key
    assert "2026-11-11" in message.dedup_key
    job.application.status = "Rejected"
    session.commit()
    assert prepare_message(session, controller) is None
    assert message.status == "cancelled"


def test_deadline_reminder_is_queued_once_and_cancelled_after_application(session, job):
    controller = BotController(42, validate_config({"reminder_time": "00:00"}))
    now = utcnow()
    tomorrow = controller.today() + timedelta(days=1)
    controller.set_state(session, "started_at", (now - timedelta(days=1)).isoformat())
    job.application_deadline = tomorrow
    job.application = Application(status="Saved")
    session.commit()

    queue_notifications(session, controller, now)
    queue_notifications(session, controller, now)
    message = session.scalars(select(BotMessage)).one()
    assert message.dedup_key.endswith(f":reminder:{job.id}:{tomorrow}:deadline")
    assert "Termin zgłoszeń mija jutro" in message.payload["text"]

    job.application.status = "Applied"
    session.commit()
    assert prepare_message(session, controller) is None
    assert message.status == "cancelled"


def test_reminders_off_cancels_queued_reminders_only_for_that_chat(session, controller, job):
    now = datetime(2026, 11, 11, 9, 30)
    member = controller.for_user(43)
    controller.set_state(session, "members", [43])
    for recipient in (controller, member):
        recipient.set_state(session, "started_at", now.isoformat())
    session.add(Application(job=job, status="Applied", next_action_date=now.date()))
    new_job = Job(
        title="Data Intern",
        company="Example",
        source="Test",
        original_url="https://example.com/new-intern",
        canonical_url="https://example.com/new-intern",
        job_hash="new-intern",
        date_discovered=now,
        match_score=80,
    )
    session.add(new_job)
    for recipient in (controller, member):
        queue_notifications(session, recipient, now)

    controller.handle(session, incoming(1, "/reminders off"))
    tomorrow = now + timedelta(days=1)
    for recipient in (controller, member):
        queue_notifications(session, recipient, tomorrow)

    messages = {row.dedup_key: row.status for row in session.scalars(select(BotMessage))}
    reminder = f"reminder:{job.id}:{now.date()}"
    assert messages[f"{controller.scope}:{reminder}:{now.date()}"] == "cancelled"
    assert f"{controller.scope}:{reminder}:{tomorrow.date()}" not in messages
    assert messages[f"{member.scope}:{reminder}:{tomorrow.date()}"] == "pending"
    assert messages[f"{controller.scope}:job:{new_job.id}"] == "pending"

    controller.handle(session, incoming(2, "/reminders on"))
    queue_notifications(session, controller, tomorrow)
    assert (
        session.scalar(
            select(BotMessage).where(
                BotMessage.dedup_key == f"{controller.scope}:{reminder}:{tomorrow.date()}"
            )
        ).status
        == "pending"
    )


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (None, "sent"),
        (httpx.ConnectError("offline"), "pending"),
        (httpx.ReadTimeout("unknown result"), "uncertain"),
        (TelegramError(429, "rate limit", 45), "pending"),
        (TelegramError(403, "blocked"), "failed"),
        (TelegramError(502, "upstream unavailable"), "uncertain"),
    ],
)
def test_delivery_records_result_and_safe_retry_policy(session, controller, error, status):
    controller.queue(session, "test", {"text": "Wiadomość"})
    session.commit()
    sessions = sessionmaker(bind=session.get_bind(), expire_on_commit=False)

    class Client:
        async def call(self, method, **payload):
            if error:
                raise error
            return {"message_id": 10}

    assert asyncio.run(deliver_one(Client(), sessions, controller))
    session.expire_all()
    message = session.scalar(select(BotMessage))
    assert message.status == status
    assert message.attempts == 1
    if status == "sent":
        assert message.sent_at is not None
    if status in {"uncertain", "failed"}:
        assert not asyncio.run(deliver_one(Client(), sessions, controller))
    if isinstance(error, TelegramError) and error.code == 429:
        assert message.available_at > utcnow() + timedelta(seconds=40)
        assert controller.state(session, "delivery_after")


def test_restart_marks_in_flight_message_uncertain(session, controller):
    controller.queue(session, "test", {"text": "Wiadomość"})
    session.commit()
    message = prepare_message(session, controller)
    assert message.status == "sending"
    recover_delivery(session, controller)
    session.refresh(message)
    assert message.status == "uncertain"
    assert prepare_message(session, controller) is None
    controller.handle(session, incoming(1, f"/delivery {message.id}"))
    session.refresh(message)
    assert message.status == "pending"


def test_client_posts_json_and_exposes_retry_after():
    async def exercise():
        def handler(request):
            assert request.url.path == "/botfake/getUpdates"
            assert request.method == "POST"
            return httpx.Response(
                429,
                json={
                    "ok": False,
                    "error_code": 429,
                    "description": "Too many requests",
                    "parameters": {"retry_after": 33},
                },
            )

        client = TelegramClient("fake")
        await client.http.aclose()
        client.http = httpx.AsyncClient(
            base_url="https://api.telegram.org/botfake/",
            transport=httpx.MockTransport(handler),
        )
        try:
            with pytest.raises(TelegramError) as captured:
                await client.call("getUpdates", timeout=25)
            assert captured.value.retry_after == 33
            assert "fake" not in str(captured.value)
        finally:
            await client.close()

    asyncio.run(exercise())
