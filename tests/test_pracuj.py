import json
from datetime import date

import httpx
from sqlalchemy import select

from app.models import Job, JobOccurrence
from app.scrapers import pracuj, registry
from app.scrapers.base import SearchCriteria
from app.services import search
from app.services.jobs import list_jobs


def offer_group(identifier, title, *, company="Example", city="Kraków", mode="Praca hybrydowa"):
    return {
        "groupId": f"group-{identifier}",
        "jobTitle": title,
        "companyName": company,
        "publishedAt": "2026-10-15T07:30:00Z",
        "expiresAt": "2099-12-01T23:30:00Z",
        "jobDescription": "Finance reporting and Power BI.",
        "workModes": [mode],
        "typesOfContract": ["Umowa zlecenie"],
        "offers": [
            {
                "partitionId": identifier,
                "offerAbsoluteUri": (
                    f"https://www.pracuj.pl/praca/finance,oferta,{identifier}?utm_source=mcp"
                ),
                "displayWorkplace": city,
            }
        ],
    }


def mock_pracuj(monkeypatch, level_pages, keyword_pages, *, detail_error=False, languages=None):
    calls = []
    client = httpx.Client

    def handle(request):
        assert str(request.url) == pracuj.MCP_URL
        assert "authorization" not in request.headers
        message = json.loads(request.content)
        method = message["method"]
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25"}
        else:
            assert request.headers["MCP-Session-Id"] == "fixture-session"
            assert request.headers["MCP-Protocol-Version"] == "2025-11-25"
            if method == "notifications/initialized":
                return httpx.Response(202)
            assert method == "tools/call"
            params = message["params"]
            calls.append(params)
            arguments = params["arguments"]
            if params["name"] == "search_job_offers":
                query = arguments["search"]
                assert query["wp"] == ["Kraków"] and query["iWhPl"] is False
                assert query["rop"] == 8
                pages = level_pages if query.get("et") == [1] else keyword_pages
                if "kw" in query:
                    assert {"staż", "praktyki", "internship"}.issubset(query["kw"])
                data = {
                    "groupedOffers": pages.get(query["pn"], []),
                    "groupedOffersTotalCount": sum(map(len, pages.values())),
                }
                result = {"structuredContent": data}
            else:
                assert params["name"] == "get_job_offer_details"
                if detail_error:
                    return httpx.Response(503)
                data = {
                    "offerId": arguments["offerId"],
                    "initialPublishedAt": "2026-10-01T08:30:00Z",
                    "sections": [{"title": "Start date", "items": ["July 2027"]}],
                    "additionalInfo": [
                        {
                            "code": "required-languages",
                            "values": (languages or {}).get(arguments["offerId"], []),
                        }
                    ],
                }
                result = {"content": [{"type": "text", "text": json.dumps(data)}]}
        payload = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        # A session can deliver a notification before the reply to this request.
        frames = 'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
        frames += f"data: {json.dumps(payload)}\n\n"
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream", "MCP-Session-Id": "fixture-session"},
            text=frames,
        )

    monkeypatch.setattr(
        pracuj.httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs),
    )
    return calls


def test_search_imports_pracuj_without_configuration_and_keeps_stable_ids(session, monkeypatch):
    polish = offer_group(101, "Staż w zespole finansowym")
    english = offer_group(102, "Data Analyst Intern", company="Example Analytics")
    outside = offer_group(103, "Finance Internship", city="Warszawa")
    remote = offer_group(104, "Risk Internship", mode="Praca zdalna")
    foreign_language = offer_group(105, "Reporting Internship", company="Example Reporting")
    regular = [offer_group(i, "Accountant") for i in range(200, 206)]
    calls = mock_pracuj(
        monkeypatch,
        {1: [polish, outside, *regular], 2: [english, foreign_language]},
        {1: [polish, remote]},
        languages={105: ["francuski", "angielski"]},
    )
    monkeypatch.setattr(search, "refresh_posting_dates", lambda _session: None)
    monkeypatch.setattr(search, "automatic_backup", lambda _engine: None)
    assert any(source.name == "Pracuj.pl" for source in registry.enabled_sources())

    first = search.run_search(session, source_names=["Pracuj.pl"])
    second = search.run_search(session, source_names=["Pracuj.pl"])

    assert first.new_jobs == second.duplicates_found == 3
    assert all(run.provider_runs[0].status == "success" for run in (first, second))
    assert [
        call["arguments"]["search"]["pn"] for call in calls if call["name"] == "search_job_offers"
    ] == [1, 2, 1] * 2
    assert (
        len(session.scalars(select(Job)).all())
        == len(session.scalars(select(JobOccurrence)).all())
        == 3
    )
    jobs = list_jobs(session, "internships_2027", minimum_score=0, today=date(2026, 10, 6))[0]
    assert {job.title for job in jobs} == {"Staż w zespole finansowym", "Data Analyst Intern"}
    assert all(job.date_posted.isoformat() == "2026-10-01" for job in jobs)
    assert all(job.application_deadline == date(2099, 12, 2) for job in jobs)
    assert all("?" not in job.original_url for job in jobs)


def test_pracuj_keeps_discovered_offers_when_details_are_unavailable(monkeypatch):
    english = offer_group(101, "Finance Internship 2027")
    mock_pracuj(monkeypatch, {1: [english]}, {}, detail_error=True)
    source = pracuj.PracujSource()

    [job] = source.search_jobs(SearchCriteria())

    assert job.title == "Finance Internship 2027"
    assert job.date_posted.isoformat() == "2026-10-15"
    assert not source.scan_complete and not source.can_confirm_absence


def test_pracuj_reads_details_after_reaching_the_pagination_limit(monkeypatch):
    english = offer_group(101, "Finance Internship")
    calls = mock_pracuj(monkeypatch, {1: [english], 2: [offer_group(102, "Finance Intern")]}, {})
    monkeypatch.setattr(pracuj, "MAX_PAGES", 1)
    source = pracuj.PracujSource()

    [job] = source.search_jobs(SearchCriteria())

    assert any(call["name"] == "get_job_offer_details" for call in calls)
    assert "Start date: July 2027" in job.description
    assert not source.scan_complete and not source.can_confirm_absence
