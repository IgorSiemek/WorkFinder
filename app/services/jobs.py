from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.models import Application, CandidateProfile, Job, SearchObservation, utcnow
from app.profiles.scope import active_scope, matching_job_filter, role_matches
from app.scrapers.base import JobPosting
from app.services.normalization import canonicalize_url
from app.services.progress import (
    APPLICATION_STATUSES,
    CLOSED_STATUSES,
    change_status,
    update_details,
)
from app.services.search import import_posting

UNSUBMITTED_STATUSES = ("Saved", "Preparing")
APPLIED_STATUSES = set(APPLICATION_STATUSES) - set(UNSUBMITTED_STATUSES)
OFFER_TOPICS = {
    "finance": (
        (
            "Financial Analysis",
            "FP&A",
            "Controlling",
            "Banking",
            "Investment Analysis",
            "Accounting",
            "Risk",
        ),
        r"(?i)\b(?:finance|financial|finans\w*|księgowo\w*|rachunkowo\w*|"
        r"accounts\s+(?:payable|receivable))\b",
    ),
    "data": (
        ("Data Analytics",),
        r"(?i)\b(?:data\s+(?:analys\w*|analytics|intern)|"
        r"anali[tz]\w*\s+danych|business\s+intelligence)\b",
    ),
}

# These patterns describe the internship period in the offer, independently of publication dates.
_YEAR_2027 = r"\b2027\b"
_INTERNSHIP = (
    r"(?:internships?|traineeships?|placements?|"
    r"program\s+(?:sta[żz]ow(?:y|e)|praktyk)|sta[żz](?:e)?|praktyki)"
)
_SEASON = (
    r"(?:summer|spring|autumn|fall|winter|lato|latem|wiosna|wiosną|jesień|jesienią|"
    r"zima|zimą|letni(?:e)?|wakacyjn(?:y|e))"
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"stycz(?:eń|nia|niu)|lut(?:y|ego|ym)|mar(?:zec|ca|cu)|kwie(?:cień|tnia|tniu)|maj(?:a|u)?|"
    r"czerw(?:iec|ca|cu)|lip(?:iec|ca|cu)|sierp(?:ień|nia|niu)|wrze(?:sień|śnia|śniu)|"
    r"październik(?:a|u)?|listopad(?:a|zie)?|grud(?:zień|nia|niu))"
)
_PERIOD_2027 = (
    rf"(?:\d{{1,2}}[./-]\d{{1,2}}[./-]|(?:{_MONTH}\s*(?:to|through|do|[–—-])\s*)?"
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?{_MONTH}(?:\s+\d{{1,2}},?)?\.?\s+|"
    rf"{_SEASON}\s+)?{_YEAR_2027}"
)
_GRADUATION_2027 = (
    rf"(?i)\b(?:class\s+of|graduat\w*(?:\s+in)?|absolwen\w*)[\s:–-]+{_PERIOD_2027}"
    rf"|{_YEAR_2027}[\s:–-]+(?:graduat\w*|absolwen\w*)\b"
)
_START_2027 = (
    rf"(?:\b{_INTERNSHIP}\s+(?:(?:will\s+)?(?:starts?|begins?|commences?|runs?|takes?\s+place)|"
    r"rozpocz(?:nie|yna|ynają)(?:\s+się)?|(?:po)?trwa(?:ją)?|od|dates?|period)|"
    r"\b(?<!application )(?<!applications )(?<!recruitment )start(?:\s+date)?(?=\s*:)|"
    r"\b(?:expected|planned)\s+start(?:\s+date)?|"
    r"\b(?:(?:data|termin)\s+rozpoczęcia(?:\s+(?:sta[żz]u|praktyk))?|"
    r"(?:termin|okres|start)\s+(?:sta[żz]u|praktyk)|rozpoczęcie(?=\s*:))|"
    r"(?:^|[.!?]\s+)(?:starts?|begins?))"
    r"[\s:–-]+(?:(?:in|on|from|w|od)\s+)?"
    rf"{_PERIOD_2027}"
)
_PROGRAM_2027 = (
    rf"\b{_INTERNSHIP}\s+(?:(?:in|w)\s+)?{_PERIOD_2027}"
    r"(?![\s:–-]+(?:graduat\w*|absolwen\w*)\b)|"
    rf"\b(?:{_SEASON}\s+{_YEAR_2027}|{_YEAR_2027}\s+{_SEASON})\s+{_INTERNSHIP}\b"
)


def recent_offer_filter(today: date, *, now: datetime | None = None) -> ColumnElement[bool]:
    week = timedelta(days=7)
    return or_(
        Job.date_posted.between(today - week, today),
        and_(Job.date_posted.is_(None), Job.date_discovered >= (now or utcnow()) - week),
    )


def open_offer_filter(today: date) -> ColumnElement[bool]:
    return and_(
        Job.is_active.is_(True),
        or_(Job.application_deadline.is_(None), Job.application_deadline >= today),
    )


def list_jobs(
    session: Session,
    view: str = "new",
    *,
    page: int = 1,
    page_size: int = 5,
    minimum_score: int = 0,
    days: int | None = None,
    posted_days: int = 0,
    hide_applied: bool = True,
    query: str = "",
    today: date | None = None,
    search_run_id: int | None = None,
    offer_filter: str = "",
) -> tuple[list[Job], int]:
    today = today or date.today()
    filters = [Job.is_demo.is_(False)]
    if view == "ignored":
        filters.append(Job.ignored.is_(True))
    elif view == "applications":
        filters.append(Job.application.has())
    else:
        filters.append(Job.ignored.is_(False))
        if view == "saved":
            filters.append(Job.application.has(Application.status.in_(UNSUBMITTED_STATUSES)))
        else:
            filters.extend([matching_job_filter(minimum_score, today), open_offer_filter(today)])
            if days is None and not posted_days:
                filters.append(recent_offer_filter(today))
            if hide_applied:
                filters.append(~Job.application.has(Application.status.in_(APPLIED_STATUSES)))
    if view == "internships_2027":
        filters.extend(
            [
                Job.is_internship,
                or_(
                    and_(
                        Job.title.regexp_match(_YEAR_2027),
                        ~Job.title.regexp_match(_GRADUATION_2027),
                    ),
                    Job.description.regexp_match(f"(?im)(?:{_START_2027}|{_PROGRAM_2027})"),
                ),
            ]
        )
    if days:
        filters.append(Job.date_discovered >= utcnow() - timedelta(days=days))
    if posted_days:
        filters.extend(
            [
                Job.date_posted >= today - timedelta(days=posted_days - 1),
                Job.date_posted <= today,
            ]
        )
    if query:
        pattern = f"%{query}%"
        filters.append(or_(Job.title.ilike(pattern), Job.company.ilike(pattern)))
    if search_run_id is not None:
        filters.append(
            select(SearchObservation.id)
            .where(
                SearchObservation.job_id == Job.id,
                SearchObservation.search_run_id == search_run_id,
                SearchObservation.outcome == "new",
            )
            .exists()
        )
    if offer_filter == "hybrid":
        filters.append(Job.remote_type == "Hybrid")
    elif offer_filter:
        categories, title_pattern = OFFER_TOPICS[offer_filter]
        topic = func.json_each(Job.categories).table_valued("value")
        filters.append(
            or_(
                select(topic.c.value).where(topic.c.value.in_(categories)).exists(),
                Job.title.regexp_match(title_pattern),
            )
        )
    total = session.scalar(select(func.count(Job.id)).where(*filters)) or 0
    jobs = session.scalars(
        select(Job)
        .where(*filters)
        .options(selectinload(Job.application), selectinload(Job.occurrences))
        .order_by(Job.match_score.desc(), Job.date_discovered.desc(), Job.id.desc())
        .offset((max(1, page) - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(jobs), total


def get_job(session: Session, job_id: int) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.is_demo:
        raise ValueError("Nie znaleziono oferty")
    return job


def job_action(session: Session, job_id: int, action: str, *, today: date | None = None) -> Job:
    job = get_job(session, job_id)
    if action == "save":
        if not job.application:
            change_status(session, job, "Saved", today=today)
    elif action == "apply":
        if job.application and job.application.status not in {"Saved", "Preparing"}:
            return job
        if job.ignored or not job.is_active:
            raise ValueError("Do aplikowania wybierz aktywną, widoczną ofertę")
        change_status(session, job, "Applied", today=today)
    elif action in {"ignore", "restore"}:
        job.ignored = action == "ignore"
    else:
        raise ValueError("Nieznana akcja")
    return job


def edit_application(
    session: Session,
    job_id: int,
    *,
    status: str | None = None,
    notes: str | None = None,
    cv_version: str | None = None,
    next_action: str | None = None,
    today: date | None = None,
) -> Job:
    # Validate before creating an application or recording any status change.
    next_date = date.fromisoformat(next_action) if next_action and next_action != "-" else None
    if status is not None and status not in APPLICATION_STATUSES:
        raise ValueError("Nieprawidłowy status aplikacji")
    job = get_job(session, job_id)
    application = change_status(
        session,
        job,
        status or (job.application.status if job.application else "Saved"),
        today=today,
    )
    update_details(
        session,
        application,
        notes=application.notes if notes is None else notes,
        cv_version=application.cv_version if cv_version is None else cv_version,
        next_action_date=application.next_action_date if next_action is None else next_date,
    )
    return job


def follow_ups(session: Session, today: date) -> list[Application]:
    return list(
        session.scalars(
            select(Application)
            .join(Job)
            .where(
                Job.is_demo.is_(False),
                Application.next_action_date <= today,
                Application.status.not_in(CLOSED_STATUSES),
            )
            .options(selectinload(Application.job).selectinload(Job.occurrences))
            .order_by(Application.next_action_date, Application.id)
        )
    )


def upcoming_deadlines(session: Session, today: date) -> list[Job]:
    return list(
        session.scalars(
            select(Job)
            .where(
                Job.is_demo.is_(False),
                Job.ignored.is_(False),
                open_offer_filter(today),
                Job.application_deadline == today + timedelta(days=1),
                Job.application.has(Application.status.in_(UNSUBMITTED_STATUSES)),
            )
            .options(selectinload(Job.application), selectinload(Job.occurrences))
            .order_by(Job.id)
        )
    )


def add_manual_job(session: Session, text: str) -> Job:
    parts = [part.strip() for part in text.split("|", 4)]
    if len(parts) < 3:
        raise ValueError("Użyj /add Tytuł stażu | Firma | https://link | Hybrid | Opis")
    title, company, url = parts[:3]
    if not title or not company or not role_matches(title):
        if active_scope() is not None:
            raise ValueError("Podaj firmę i tytuł zgodny z wymaganiami tego profilu")
        raise ValueError("Podaj nazwę firmy i tytuł wskazujący staż lub praktyki")
    canonicalize_url(url)
    remote = parts[3] if len(parts) > 3 else "On-site"
    scope = active_scope()
    modes = (
        {"Hybrid", "On-site", "Remote"}
        if scope and scope["remote_allowed"]
        else {"Hybrid", "On-site"}
    )
    if remote not in modes:
        raise ValueError("Tryb pracy: Hybrid lub On-site")
    city = scope["locations"][0] if scope and scope["locations"] else "Kraków"
    if scope and remote == "Remote":
        city = "Remote"
    job, _ = import_posting(
        session,
        JobPosting(
            source="Manual",
            source_job_id=None,
            title=title,
            company=company,
            url=url,
            location=f"{city} · {remote}",
            remote_type=remote,
            description=parts[4] if len(parts) > 4 else "",
            raw_payload={"manual": True},
        ),
        session.scalar(select(CandidateProfile).limit(1)),
    )
    return job
