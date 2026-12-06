from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import CandidateProfile, Job
from app.profiles.scope import active_scope, location_matches
from app.scrapers.common import is_internship_role, is_senior_role
from app.services.language_requirements import (
    DECLARED_LANGUAGES_KEY,
    LANGUAGE_MISMATCH_KEY,
    missing_language_requirements,
)

EXCEL_PATTERN = re.compile(r"\bexcel\b", re.IGNORECASE)
MANUAL_SCORE_FLOOR_KEY = "_manual_score_floor"

SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "Excel": ("excel", "spreadsheets"),
    "SQL": ("sql", "postgresql", "mysql"),
    "Python": ("python",),
    "Power BI": ("power bi", "powerbi"),
    "Data analysis": ("data analysis", "data analytics", "analiza danych", "analityk danych"),
    "Statistics": ("statistics", "statystyka"),
    "Financial analysis": ("financial analysis", "analiza finansowa", "analityk finansowy"),
    "Accounting": ("accounting", "księgowość", "financial statements"),
    "FP&A": ("fp&a", "financial planning"),
    "Budgeting": ("budgeting", "budżetowanie"),
    "Forecasting": ("forecasting", "prognozowanie"),
    "KPI": ("kpi", "key performance indicator"),
    "Variance analysis": ("variance analysis", "analiza odchyleń"),
    "Reporting": ("reporting", "raportowanie"),
    "English": ("english", "angielski"),
    "SAP": ("sap",),
    "Presentation": ("presentation", "powerpoint"),
}

CATEGORY_TERMS: dict[str, tuple[str, ...]] = {
    "Financial Analysis": (
        "financial analyst",
        "finance analyst",
        "financial analysis",
        "analiza finansowa",
        "analityk finansowy",
    ),
    "FP&A": ("fp&a", "financial planning", "forecasting"),
    "Controlling": ("controlling", "controller", "variance analysis"),
    "Data Analytics": (
        "data analyst",
        "data analysis",
        "data analytics",
        "analityk danych",
        "analiza danych",
        "business intelligence",
        "bi analyst",
        "bi intern",
        "sql",
        "power bi",
        "powerbi",
    ),
    "Business Analysis": ("business analyst", "business analysis"),
    "Risk": ("risk", "credit analyst", "ryzyko", "ryzyka", "analityk kredytowy"),
    "Banking": ("bank", "banking", "treasury"),
    "Investment Analysis": ("investment", "portfolio", "equity research"),
    "Research/Economics": ("research", "economic", "economics"),
    "Accounting": ("accounting", "ledger", "financial statements"),
    "Consulting": ("consulting", "consultant"),
    "Operations": ("operations", "process"),
}


@dataclass(slots=True)
class MatchResult:
    score: int
    explanation: list[dict[str, object]]
    skills: list[str]
    missing_skills: list[str]
    categories: list[str]


def extract_skills(text: str) -> list[str]:
    content = text.casefold()
    skills = [
        name
        for name, aliases in SKILL_ALIASES.items()
        if any(alias in content for alias in aliases)
    ]
    if "Excel" in skills and not (EXCEL_PATTERN.search(content) or "spreadsheets" in content):
        skills.remove("Excel")
    return skills


def classify_job(text: str) -> list[str]:
    content = text.casefold()
    found = [
        name for name, terms in CATEGORY_TERMS.items() if any(term in content for term in terms)
    ]
    return found or ["Other"]


def update_job_match(job: Job, profile: CandidateProfile | None = None) -> None:
    result = score_job(job, profile)
    payload = dict(job.raw_payload or {})
    declared = payload.get(DECLARED_LANGUAGES_KEY)
    missing_languages = missing_language_requirements(
        job.title,
        job.description or "",
        job.requirements or "",
        declared if isinstance(declared, list) else [],
        (profile.languages or []) if profile else [],
    )
    if missing_languages:
        payload[LANGUAGE_MISMATCH_KEY] = True
        result.explanation.insert(
            0,
            {
                "label": "Wymagany język spoza profilu · " + ", ".join(missing_languages),
                "points": -result.score,
            },
        )
        result.score = 0
    else:
        payload.pop(LANGUAGE_MISMATCH_KEY, None)
    if payload != (job.raw_payload or {}):
        job.raw_payload = payload
    job.match_score = result.score
    job.match_explanation = result.explanation
    job.skills = result.skills
    job.missing_skills = result.missing_skills
    job.categories = result.categories


def score_job(job: Job, profile: CandidateProfile | None = None) -> MatchResult:
    if active_scope() is not None:
        return score_personal_job(job, profile)
    text = " ".join(
        value or ""
        for value in [
            job.title,
            job.description,
            job.requirements,
            job.responsibilities,
            job.employment_type,
        ]
    ).casefold()
    explanation: list[dict[str, object]] = []
    score = 20

    def add(label: str, points: int) -> None:
        nonlocal score
        score += points
        explanation.append({"label": label, "points": points})

    if is_internship_role(job.title, job.employment_type, job.seniority):
        add("Internship or trainee level", 20)
    positive = [
        (("junior", "entry level", "graduate", "młodszy"), "Entry-level seniority", 14),
        (("financial analysis", "finance", "fp&a", "controlling", "finansow"), "Finance focus", 12),
        (
            (
                "analyst",
                "analysis",
                "analytics",
                "analityk",
                "analitycz",
                "business intelligence",
                "bi intern",
            ),
            "Analytical work",
            12,
        ),
        (
            (
                "risk analyst",
                "risk intern",
                "risk control",
                "credit risk",
                "market risk",
                "model risk",
                "operational risk",
                "risk management",
                "analityk ryzyka",
                "zarządzanie ryzykiem",
            ),
            "Risk analysis",
            12,
        ),
        (("reporting", "kpi", "forecast", "budget", "variance"), "Reporting and planning", 8),
        (("sql",), "SQL", 7),
        (("python", "power bi", "powerbi"), "Analytics technology", 5),
    ]
    for terms, label, points in positive:
        if any(term in text for term in terms):
            add(label, points)
    if EXCEL_PATTERN.search(text):
        add("Excel", 7)
    if is_senior_role(job.title) or is_senior_role(job.seniority or ""):
        add("Senior role", -28)
    negative = [
        (("5+ years", "five years", "6+ years"), "Extensive experience required", -18),
        (("sales representative", "call center", "customer support"), "Sales/support focus", -22),
        (("software engineer", "devops", "site reliability"), "Unrelated engineering role", -25),
    ]
    for terms, label, points in negative:
        if any(term in text for term in terms):
            add(label, points)
    if "krak" in job.location.casefold() or "cracow" in job.location.casefold():
        add("Kraków location", 8)

    manual_floor = (job.raw_payload or {}).get(MANUAL_SCORE_FLOOR_KEY)
    if type(manual_floor) is int and 0 <= manual_floor <= 100 and manual_floor > score:
        add("Ręczna ocena dopasowania", manual_floor - score)

    skills = extract_skills(text)
    profile_skills = {
        item.casefold() for item in ((profile.skills + profile.technologies) if profile else [])
    }
    missing = [skill for skill in skills if skill.casefold() not in profile_skills]
    categories = classify_job(text)
    return MatchResult(min(100, max(0, score)), explanation, skills, missing, categories)


def score_personal_job(job: Job, profile: CandidateProfile | None) -> MatchResult:
    scope = active_scope()
    text = " ".join(
        value or ""
        for value in (
            job.title,
            job.description,
            job.requirements,
            job.responsibilities,
        )
    ).casefold()
    terms = list(dict.fromkeys((profile.skills + profile.technologies) if profile else []))
    found = [term for term in terms if term.casefold() in text]
    missing = [term for term in terms if term not in found]
    titles = scope["titles"] or (profile.preferred_jobs if profile else [])
    title_points = 35 if any(term.casefold() in job.title.casefold() for term in titles) else 0
    skill_points = round(25 * len(found) / len(terms)) if terms else 0
    location_points = (
        10 if location_matches(job.location, remote=job.remote_type == "Remote") else 0
    )
    reasons = [
        {"label": label, "points": points}
        for label, points in (
            ("Base match", 30),
            ("Preferred role", title_points),
            ("Profile skills", skill_points),
            ("Preferred location", location_points),
        )
        if points
    ]
    return MatchResult(
        30 + title_points + skill_points + location_points,
        reasons,
        found,
        missing,
        classify_job(text),
    )
