from __future__ import annotations

from datetime import date

from app.scrapers.base import JobPosting
from app.services.deduplication import postings_match
from app.services.search import import_posting
from app.telegram.views import job_card


def posting(title: str, url: str = "https://jobs.example/one", source: str = "A") -> JobPosting:
    return JobPosting(
        source=source,
        source_job_id=None,
        url=url,
        title=title,
        company="Acme Sp. z o.o.",
        location="Kraków, Poland",
        description="Analyze financial data, prepare monthly reporting and support budgeting. " * 3,
    )


def test_finance_intern_title_variants_are_duplicates() -> None:
    assert postings_match(
        posting("Financial Analyst Intern"),
        posting("Finance Analyst Internship", "https://other.example/42", "B"),
    )


def test_finance_and_risk_roles_remain_distinct() -> None:
    assert not postings_match(
        posting("Finance Analyst Intern"),
        posting("Risk Analyst Intern", "https://other.example/42", "B"),
    )


def test_same_role_with_distinct_required_languages_remains_separate() -> None:
    assert not postings_match(
        posting("International Client Service Operations Intern with French"),
        posting(
            "International Client Service Operations Intern with German",
            "https://other.example/42",
            "B",
        ),
    )


def test_source_id_wins() -> None:
    left = posting("Analyst Intern")
    right = posting("Completely renamed position")
    left.source_job_id = right.source_job_id = "123"
    assert postings_match(left, right)


def test_import_preserves_second_source_as_occurrence(session) -> None:  # noqa: ANN001
    first, outcome_one = import_posting(session, posting("Financial Analyst Intern"))
    session.commit()
    second, outcome_two = import_posting(
        session,
        posting("Finance Analyst Internship", "https://other.example/42", "B"),
    )
    session.commit()
    assert outcome_one == "new"
    assert outcome_two == "duplicate"
    assert second.id == first.id
    assert len(second.occurrences) == 2


def test_manual_jobs_without_source_ids_do_not_all_merge(session) -> None:  # noqa: ANN001
    first = posting("Finance Analyst Intern", "https://jobs.example/finance", "Manual")
    second = posting("Risk Analyst Intern", "https://jobs.example/risk", "Manual")
    imported_first, _ = import_posting(session, first)
    session.commit()
    imported_second, outcome = import_posting(session, second)
    session.commit()
    assert outcome == "new"
    assert imported_first.id != imported_second.id


def test_distinct_provider_requisitions_are_not_merged_by_similar_titles(session) -> None:  # noqa: ANN001
    first = posting("Intern Software Developer (Java)", "https://example.com/java", "Workday")
    second = posting("Intern Software Developer (C++)", "https://example.com/cpp", "Workday")
    first.source_job_id = "R100"
    second.source_job_id = "R101"
    assert not postings_match(first, second)
    job_one, _ = import_posting(session, first)
    session.commit()
    job_two, outcome = import_posting(session, second)
    session.commit()
    assert outcome == "new"
    assert job_one.id != job_two.id


def test_grouped_portal_and_employer_offers_keep_both_links_and_update_deadline(session):
    employer = posting("Financial Analyst Intern", source="BBH Careers")
    employer.company = "BBH"
    employer.source_job_id = "R100"
    portal = posting("Finance Analyst Internship", "https://other.example/101", "Pracuj.pl")
    portal.company = "Brown Brothers Harriman (Poland) Sp. z o.o."
    portal.location = "Kraków, Podgórze"
    portal.source_job_id = "101"
    portal.application_deadline = date(2026, 12, 12)
    first, _ = import_posting(session, employer)
    duplicate, outcome = import_posting(session, portal)
    session.commit()

    assert outcome == "duplicate" and duplicate.id == first.id
    card = job_card(first)
    assert "Zgłoszenia do 12.12.2026" in card["text"]
    assert [row[0] for row in card["reply_markup"]["inline_keyboard"][:2]] == [
        {"text": "BBH Careers", "url": employer.url},
        {"text": "Pracuj.pl", "url": portal.url},
    ]
    portal.application_deadline = date(2026, 12, 15)
    import_posting(session, portal)
    assert first.application_deadline == date(2026, 12, 15)

    portal.url = "https://other.example/102"
    portal.source_job_id = "102"
    second, outcome = import_posting(session, portal)
    assert outcome == "new" and second.id != first.id
