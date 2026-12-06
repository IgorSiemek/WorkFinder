from __future__ import annotations

import re
from contextlib import suppress
from difflib import SequenceMatcher

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Job, JobOccurrence
from app.scrapers.base import JobPosting
from app.services.language_requirements import title_language_groups
from app.services.normalization import (
    canonicalize_url,
    description_fingerprint,
    normalize_company,
    normalize_location,
    normalize_title,
)

_BBH_NAMES = {"bbh", "brown brothers harriman", "brown brothers harriman poland"}


def _company_key(value: str) -> str:
    normalized = normalize_company(value)
    return "bbh" if normalized in _BBH_NAMES else normalized


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right).ratio()


def postings_match(left: JobPosting | Job, right: JobPosting | Job) -> bool:
    left_source_id = getattr(left, "source_job_id", None)
    right_source_id = getattr(right, "source_job_id", None)
    if left.source == right.source and left_source_id and left_source_id == right_source_id:
        return True
    try:
        left_url = canonicalize_url(getattr(left, "url", None) or left.canonical_url)
        right_url = canonicalize_url(getattr(right, "url", None) or right.canonical_url)
        if left_url == right_url:
            return True
    except ValueError:
        pass
    # Different requisitions from one provider remain separate even with similar titles.
    if left.source == right.source and left_source_id and right_source_id:
        return False
    if _company_key(left.company) != _company_key(right.company):
        return False
    left_location = normalize_location(left.location)
    right_location = normalize_location(right.location)
    if left_location != right_location and not (
        "krakow" in left_location.split() and "krakow" in right_location.split()
    ):
        return False
    left_title = normalize_title(left.title)
    right_title = normalize_title(right.title)
    left_languages = {frozenset(group) for group in title_language_groups(left.title)}
    right_languages = {frozenset(group) for group in title_language_groups(right.title)}
    if left_languages and right_languages and left_languages != right_languages:
        return False
    left_years = set(re.findall(r"\b20\d{2}\b", left_title))
    right_years = set(re.findall(r"\b20\d{2}\b", right_title))
    if left_years and right_years and left_years.isdisjoint(right_years):
        return False
    generic_title_words = {
        "analyst",
        "intern",
        "junior",
        "entry",
        "level",
        "graduate",
        "assistant",
    }
    left_focus = set(left_title.split()) - generic_title_words
    right_focus = set(right_title.split()) - generic_title_words
    if left_focus and right_focus and left_focus.isdisjoint(right_focus):
        return False
    title_score = similarity(left_title, right_title)
    left_desc = description_fingerprint(left.description)
    right_desc = description_fingerprint(right.description)
    if left_desc == right_desc and len(left.description) > 80:
        return title_score >= 0.82
    return title_score >= 0.84


def find_exact_duplicate(session: Session, posting: JobPosting) -> Job | None:
    """Match stable IDs and known URLs, including secondary provider occurrences."""
    direct_conditions = [
        (JobOccurrence.source == posting.source) & (JobOccurrence.url == posting.url)
    ]
    with suppress(ValueError):
        direct_conditions.append(Job.canonical_url == canonicalize_url(posting.url))
    if posting.source_job_id:
        direct_conditions.extend(
            [
                (Job.source == posting.source) & (Job.source_job_id == posting.source_job_id),
                (JobOccurrence.source == posting.source)
                & (JobOccurrence.source_job_id == posting.source_job_id)
                & (
                    (Job.source != posting.source)
                    | Job.source_job_id.is_(None)
                    | (Job.source_job_id == posting.source_job_id)
                ),
            ]
        )
    return session.scalar(
        select(Job).outerjoin(JobOccurrence).where(or_(*direct_conditions)).limit(1)
    )


def find_duplicate(session: Session, posting: JobPosting) -> Job | None:
    # Normal imports require a valid URL even when an employer ID already matches.
    canonicalize_url(posting.url)
    direct = find_exact_duplicate(session, posting)
    if direct:
        return direct
    tokens = (
        ("BBH", "Brown") if _company_key(posting.company) == "bbh" else posting.company.split()[:1]
    )
    if not tokens:
        return None
    query = select(Job).where(or_(*(Job.company.ilike(f"%{token[:40]}%") for token in tokens)))
    if posting.source_job_id:
        query = query.where(
            ~Job.occurrences.any(
                (JobOccurrence.source == posting.source)
                & JobOccurrence.source_job_id.is_not(None)
                & (JobOccurrence.source_job_id != posting.source_job_id)
            )
        )
    candidates = session.scalars(query.order_by(Job.id))
    return next((job for job in candidates if postings_match(job, posting)), None)
