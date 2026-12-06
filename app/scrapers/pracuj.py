from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, time
from itertools import count
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

import httpx

from app.config import settings
from app.scrapers.base import JobPosting, JobSource, SearchCriteria
from app.scrapers.common import is_internship_role, is_talent_pool, plain_text
from app.scrapers.publication_dates import PublicationDate, date_evidence, source_date
from app.services.language_requirements import DECLARED_LANGUAGES_KEY
from app.services.normalization import canonicalize_url

MCP_URL = "https://filtrujacyfranciszek.pracuj.pl/mcp"
OFFER_PATH = re.compile(r"/praca/[^/\\\s?#]+,oferta,([0-9]+)/?\Z", re.I)
PAGE_SIZE = 8  # The search tool paginates grouped offers in pages of eight.
MAX_PAGES = 12
MAX_DETAILS = 48
SEARCH_TERMS = ["staż", "praktyki", "internship", "trainee", "student placement", "working student"]
WARSAW = ZoneInfo("Europe/Warsaw")


class PracujMcp:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.request_ids = count(1)

    def initialize(self) -> None:
        result = self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "WorkFinder", "version": "1.0"},
            },
        )
        if not isinstance(result.get("protocolVersion"), str):
            raise ValueError("Pracuj.pl MCP did not negotiate a protocol version")
        self.client.headers["MCP-Protocol-Version"] = result["protocolVersion"]
        self.request("notifications/initialized", notification=True)

    def request(
        self, method: str, params: dict | None = None, *, notification: bool = False
    ) -> dict:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notification:
            message["id"] = next(self.request_ids)
        with self.client.stream("POST", MCP_URL, json=message) as response:
            response.raise_for_status()
            if session_id := response.headers.get("MCP-Session-Id"):
                self.client.headers["MCP-Session-Id"] = session_id
            if notification:
                return {}
            if "text/event-stream" in response.headers.get("content-type", ""):
                result = self.event_result(response, message["id"])
            else:
                response.read()
                result = response.json()
        if not isinstance(result, dict) or result.get("id") != message["id"] or "error" in result:
            raise ValueError(f"Pracuj.pl MCP did not complete {method}")
        if not isinstance(result.get("result"), dict):
            raise ValueError(f"Pracuj.pl MCP returned an invalid result for {method}")
        return result["result"]

    @staticmethod
    def event_result(response: httpx.Response, request_id: int) -> dict:
        data: list[str] = []
        for line in response.iter_lines():
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
            elif not line and data:
                event = json.loads("\n".join(data))
                data.clear()
                if isinstance(event, dict) and event.get("id") == request_id:
                    return event
        return json.loads("\n".join(data)) if data else {}

    def call(self, tool: str, arguments: dict) -> dict:
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        if result.get("isError"):
            raise ValueError(f"Pracuj.pl MCP returned an error for {tool}")
        data = result.get("structuredContent")
        if not isinstance(data, dict):
            content = result.get("content", [])
            if content and content[0].get("type") == "text":
                data = json.loads(content[0]["text"])
        if not isinstance(data, dict):
            raise ValueError(f"Pracuj.pl MCP returned no structured data for {tool}")
        return data


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [text for item in value if isinstance(item, str) and (text := plain_text(item))]


def _offer_url(value: object, identifier: int) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (
        url.scheme == "https"
        and url.netloc in {"www.pracuj.pl", "pracuj.pl"}
        and (match := OFFER_PATH.fullmatch(unquote(url.path)))
        and match[1] == str(identifier)
    ):
        return canonicalize_url(value)
    return None


def _remote_type(group: dict, details: dict) -> str:
    modes = {value.casefold() for value in _strings(group.get("workModes"))}
    modes.update(str(mode.get("code")) for mode in details.get("workModeDetails") or [])
    if modes & {"hybrid", "praca hybrydowa"}:
        return "Hybrid"
    if modes & {"home-office", "praca zdalna"} and not modes & {
        "full-office",
        "praca stacjonarna",
        "mobile",
        "praca mobilna",
    }:
        return "Remote"
    return "On-site"


def _expiration(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time.max, tzinfo=WARSAW)
        expires = datetime.fromisoformat(value)
    except ValueError:
        return None
    return expires if expires.tzinfo else expires.replace(tzinfo=WARSAW)


def _posting(group: dict, offer: dict, details: dict) -> JobPosting | None:
    identifier = offer["partitionId"]
    expires = _expiration(details.get("expiresAt")) or _expiration(group.get("expiresAt"))
    if expires is not None and expires <= datetime.now(UTC):
        return None
    url = _offer_url(offer.get("offerAbsoluteUri"), identifier)
    title = plain_text(group.get("jobTitle"))
    company = plain_text(group.get("companyName"))
    location = plain_text(offer.get("displayWorkplace"))
    if not (url and title and company and location):
        raise ValueError("Pracuj.pl returned an offer with missing or invalid fields")
    employment = ", ".join(_strings(group.get("typesOfContract"))) or "Not specified"
    if not is_internship_role(title, employment):
        return None
    summary = plain_text(group.get("jobDescription"))
    sections = []
    for section in details.get("sections") or []:
        items = _strings(section.get("items"))
        if items:
            heading = plain_text(section.get("title"))
            body = "\n".join(items)
            sections.append(f"{heading}: {body}" if heading else body)
    description = "\n\n".join(sections) if sections else summary
    if is_talent_pool(title, description):
        return None
    published_key = (
        "initialPublishedAt" if source_date(details.get("initialPublishedAt")) else "publishedAt"
    )
    published = details.get(published_key) or group.get(published_key)
    posted = source_date(published)
    evidence = (
        PublicationDate(posted, f"Pracuj.pl {published_key}", str(published))
        if posted
        else PublicationDate()
    )
    payload = {"discovery": "pracuj-mcp", "_publication_check": date_evidence(evidence, url)}
    additional_info = details.get("additionalInfo")
    if isinstance(additional_info, list):
        payload[DECLARED_LANGUAGES_KEY] = [
            language
            for entry in additional_info
            if isinstance(entry, dict) and entry.get("code") == "required-languages"
            for language in _strings(entry.get("values"))
        ]
    return JobPosting(
        source=PracujSource.name,
        source_job_id=str(identifier),
        url=url,
        title=title,
        company=company,
        location=location,
        employment_type=employment,
        remote_type=_remote_type(group, details),
        description=description[:24_000],
        date_posted=posted,
        raw_payload=payload,
        application_deadline=expires.astimezone(WARSAW).date() if expires else None,
    )


class PracujSource(JobSource):
    name = "Pracuj.pl"
    description = "Oficjalne wyszukiwanie Pracuj.pl przez MCP w języku polskim i angielskim."

    def search_jobs(self, criteria: SearchCriteria) -> list[JobPosting]:
        self.scan_complete = True
        self.can_confirm_absence = False
        self.last_search_note = ""
        offers: dict[int, tuple[dict, dict]] = {}
        results = []
        cities = list(
            dict.fromkeys(
                "Kraków" if city.casefold() == "cracow" else city for city in criteria.locations
            )
        )
        fields = {"wp": cities, "iWhPl": criteria.remote_allowed, "languageCode": "pl"}
        with httpx.Client(
            timeout=min(settings.request_timeout_seconds, 8),
            headers={
                "Accept": "application/json, text/event-stream",
                "User-Agent": settings.user_agent,
            },
        ) as client:
            mcp = PracujMcp(client)
            mcp.initialize()
            try:
                self.read_offers(mcp, fields | {"et": [1]}, offers)
                self.read_offers(mcp, fields | {"kw": SEARCH_TERMS}, offers)
            except (httpx.HTTPError, ValueError):
                if not offers:
                    raise
                self.scan_complete = False
                self.last_search_note = "Przerwano pobieranie listy ofert Pracuj.pl."
            details_available = True
            for index, (identifier, (group, offer)) in enumerate(offers.items()):
                details = {}
                if details_available and index < MAX_DETAILS:
                    try:
                        details = mcp.call(
                            "get_job_offer_details", {"offerId": identifier, "languageCode": "pl"}
                        )
                        if details.get("offerId") != identifier:
                            raise ValueError("Pracuj.pl returned details for another offer")
                    except (httpx.HTTPError, ValueError):
                        details = {}
                        details_available = False
                        self.scan_complete = False
                        self.last_search_note = "Część ofert Pracuj.pl ma tylko skrócony opis."
                try:
                    if job := _posting(group, offer, details):
                        results.append(job)
                except (TypeError, ValueError):
                    self.scan_complete = False
                    self.last_search_note = "Pominięto ofertę Pracuj.pl z nieprawidłowymi polami."
        self.can_confirm_absence = self.scan_complete
        return results

    def read_offers(
        self, mcp: PracujMcp, fields: dict, offers: dict[int, tuple[dict, dict]]
    ) -> None:
        groups_seen: set[str] = set()
        for page in range(1, MAX_PAGES + 1):
            result = mcp.call(
                "search_job_offers", {"search": fields | {"pn": page, "rop": PAGE_SIZE}}
            )
            total = result.get("groupedOffersTotalCount")
            groups = result.get("groupedOffers")
            if type(total) is not int or total < 0 or not isinstance(groups, list):
                raise ValueError("Pracuj.pl returned an invalid page of offers")
            for group in groups:
                groups_seen.add(group["groupId"])
                title = plain_text(group.get("jobTitle"))
                employment = ", ".join(_strings(group.get("typesOfContract")))
                if not is_internship_role(title, employment):
                    continue
                for offer in group.get("offers") or []:
                    identifier = offer.get("partitionId")
                    if type(identifier) is int and identifier > 0:
                        offers.setdefault(identifier, (group, offer))
            if page * PAGE_SIZE >= total and len(groups_seen) == total:
                return
            if not groups or page * PAGE_SIZE >= total:
                break
        self.scan_complete = False
        self.last_search_note = "Paginacja Pracuj.pl nie zwróciła pełnej listy ofert."
