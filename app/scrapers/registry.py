from __future__ import annotations

from dataclasses import dataclass

from app.scrapers.arbeitnow import ArbeitnowSource
from app.scrapers.base import JobSource
from app.scrapers.business_centres import JibeCareersSource, OracleCareersSource, SAPCareersSource
from app.scrapers.career_pages import CareerPageConfig, CareerPageSource
from app.scrapers.deloitte import DeloitteSource
from app.scrapers.early_careers import ICIMSSource, LundbeckSource, TEConnectivitySource
from app.scrapers.employer_feeds import AliorSource, HitachiSource, PhenomSource
from app.scrapers.ibm import IBMSource
from app.scrapers.pracuj import PracujSource
from app.scrapers.structured_careers import SmartRecruitersSource, TauronSource
from app.scrapers.workday import WorkdayConfig, WorkdaySource


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    status: str
    note: str


def _company_sources() -> list[JobSource]:
    workday_sources = [
        WorkdaySource(
            WorkdayConfig(
                name="ABB Careers",
                company="ABB",
                host="abb.wd3.myworkdayjobs.com",
                tenant="abb",
                site="External_Career_Page",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Shell Careers",
                company="Shell",
                host="shell.wd3.myworkdayjobs.com",
                tenant="shell",
                site="Proactive",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="BBH Careers",
                company="BBH",
                host="bbh.wd5.myworkdayjobs.com",
                tenant="bbh",
                site="BBH",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Aptiv Careers",
                company="Aptiv",
                host="aptiv.wd5.myworkdayjobs.com",
                tenant="aptiv",
                site="APTIV_CAREERS",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="State Street Careers",
                company="State Street",
                host="statestreet.wd1.myworkdayjobs.com",
                tenant="statestreet",
                site="Global",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Motorola Solutions Careers",
                company="Motorola Solutions",
                host="motorolasolutions.wd5.myworkdayjobs.com",
                tenant="motorolasolutions",
                site="Careers",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Rolls-Royce Careers",
                company="Rolls-Royce",
                host="rollsroyce.wd3.myworkdayjobs.com",
                tenant="rollsroyce",
                site="Intern_Graduate",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Huntsman Careers",
                company="Huntsman",
                host="huntsman.wd1.myworkdayjobs.com",
                tenant="huntsman",
                site="Huntsman",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Electrolux Careers",
                company="Electrolux",
                host="electrolux.wd3.myworkdayjobs.com",
                tenant="electrolux",
                site="ElectroluxCareerSite",
                search_text="Cracow",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="Ecolab Careers",
                company="Ecolab",
                host="ecolab.wd1.myworkdayjobs.com",
                tenant="ecolab",
                site="Ecolab_External",
            )
        ),
        WorkdaySource(
            WorkdayConfig(
                name="IG Group Careers",
                company="IG Group",
                host="ig.wd103.myworkdayjobs.com",
                tenant="ig",
                site="EXT_IG",
            )
        ),
    ]
    pages = [
        CareerPageConfig("IBM Careers", "IBM", "https://www.ibm.com/careers/search?q=Krakow"),
        CareerPageConfig("Sappi Careers", "Sappi", "https://careers.sappi.com/search/"),
        CareerPageConfig(
            "Deloitte Careers",
            "Deloitte",
            "https://apply.deloittece.com/en_US/careers/SearchJobs/",
        ),
        CareerPageConfig(
            "Herbalife Careers",
            "Herbalife",
            "https://careersen-herbalife.icims.com/jobs/search?searchLocation=Krakow",
        ),
        CareerPageConfig("Kärcher Careers", "Kärcher", "https://careers.kaercher.com/search/"),
        CareerPageConfig(
            "GGS IT Consulting Careers",
            "GGS IT Consulting",
            "https://jobs.smartrecruiters.com/GGSITConsultingGoGlobalServices",
        ),
        CareerPageConfig(
            "TAURON Dystrybucja Careers",
            "TAURON Dystrybucja",
            "https://www.tauron-dystrybucja.pl/oferty-pracy",
        ),
        CareerPageConfig("Aon Careers", "Aon", "https://jobs.aon.com/jobs"),
        CareerPageConfig("Zurich Careers", "Zurich", "https://www.careers.zurich.com/search/"),
        CareerPageConfig(
            "Verisk Careers",
            "Verisk",
            "https://fa-ewmy-saasfaprod1.fa.ocs.oraclecloud.com/"
            "hcmUI/CandidateExperience/en/sites/CX_1/jobs",
        ),
        CareerPageConfig(
            "International Paper Careers",
            "International Paper",
            "https://jobs.internationalpaper.com/hcmUI/CandidateExperience/en/sites/CX_1/jobs",
        ),
        CareerPageConfig(
            "Kingfisher Careers",
            "Kingfisher",
            "https://careers-kingfisher2.icims.com/jobs/search",
        ),
        CareerPageConfig(
            "Hitachi Careers",
            "Hitachi",
            "https://careers.hitachi.com/jobs",
        ),
        CareerPageConfig(
            "UBS Careers",
            "UBS",
            "https://jobs.ubs.com/TGnewUI/Search/home/"
            "HomeWithPreLoad?LinkID=12815&PageType=searchResults&"
            "SearchType=linkquery&partnerid=25008&siteid=5012",
        ),
        CareerPageConfig(
            "HID Careers",
            "HID",
            "https://careers.hidglobal.com/?field_jp_location_term_target_id=3174",
            True,
        ),
        CareerPageConfig(
            "HSBC Careers",
            "HSBC",
            "https://mycareer.hsbc.com/en_GB/external/SearchJobs/"
            "?pipelineRecordsPerPage=100&location=Krakow",
            True,
        ),
        CareerPageConfig(
            "Alior Careers",
            "Alior",
            "https://www.aliorbank.pl/dodatkowe-informacje/kariera/aktualne-oferty-pracy.html",
        ),
        CareerPageConfig(
            "Capgemini Careers",
            "Capgemini",
            "https://careers.capgemini.com/search/"
            "?createNewAlert=false&q=&locationsearch=Krak%C3%B3w",
            True,
        ),
        CareerPageConfig(
            "PMI Careers",
            "Philip Morris International",
            "https://join.pmicareers.com/gb/en/search-results",
            True,
        ),
        CareerPageConfig(
            "HEINEKEN Careers",
            "HEINEKEN Global Shared Services",
            "https://careers.theheinekencompany.com/Job-Listing?operatings_company%5B0%5D=272",
            True,
        ),
        CareerPageConfig(
            "Cisco Careers",
            "Cisco",
            "https://careers.cisco.com/global/en/search-results",
            True,
        ),
        CareerPageConfig("HAVI Careers", "HAVI", "https://jobs.havi.com/search/"),
        CareerPageConfig("PepsiCo Careers", "PepsiCo", "https://www.pepsicojobs.com/main/jobs"),
        CareerPageConfig(
            "Euroclear Careers",
            "Euroclear",
            "https://don.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1003/jobs",
        ),
        CareerPageConfig(
            "Lundbeck Careers",
            "Lundbeck",
            "https://jobs.lundbeck/search/",
        ),
        CareerPageConfig(
            "TE Connectivity Careers", "TE Connectivity", "https://careers.te.com/search/"
        ),
        CareerPageConfig(
            "StoneX Careers", "StoneX", "https://english-stonex.icims.com/jobs/search"
        ),
    ]
    adapters = {
        "IBM": IBMSource,
        "Sappi": SAPCareersSource,
        "Deloitte": DeloitteSource,
        "Herbalife": ICIMSSource,
        "Kärcher": SAPCareersSource,
        "GGS IT Consulting": SmartRecruitersSource,
        "TAURON Dystrybucja": TauronSource,
        "Aon": JibeCareersSource,
        "Zurich": SAPCareersSource,
        "Verisk": OracleCareersSource,
        "International Paper": OracleCareersSource,
        "Kingfisher": ICIMSSource,
        "Hitachi": HitachiSource,
        "Alior": AliorSource,
        "Philip Morris International": PhenomSource,
        "Cisco": PhenomSource,
        "HAVI": SAPCareersSource,
        "PepsiCo": JibeCareersSource,
        "Euroclear": OracleCareersSource,
        "Lundbeck": LundbeckSource,
        "TE Connectivity": TEConnectivitySource,
        "StoneX": ICIMSSource,
    }
    return workday_sources + [
        adapters.get(config.company, CareerPageSource)(config) for config in pages
    ]


def enabled_sources() -> list[JobSource]:
    from app.profiles.context import current_profile

    if current_profile() is not None:
        from app.profiles.sources import PersonalArbeitnowSource, PersonalWorkdaySource

        return [
            PersonalArbeitnowSource(),
            *[
                PersonalWorkdaySource(source.config)
                for source in _company_sources()
                if isinstance(source, WorkdaySource)
            ],
        ]
    return [ArbeitnowSource(), PracujSource(), *_company_sources()]


def company_career_pages() -> dict[str, dict[str, str]]:
    pages = {
        "Jacobs": {"url": "https://careers.jacobs.com/", "mode": "Manual"},
        "i2i Pipelines": {"url": "https://www.pracuj.pl/praca?eid=1074045788", "mode": "Manual"},
        "EPAM": {"url": "https://careers.epam.com/en/jobs/poland", "mode": "Manual"},
    }
    for source in _company_sources():
        config = source.config
        url = (
            config.url
            if isinstance(source, CareerPageSource)
            else (f"https://{config.host}/en-US/{config.site}")
        )
        pages[config.company] = {
            "url": url,
            "mode": "Limited" if type(source) is CareerPageSource else "Automatic",
        }
    return pages


def provider_catalog() -> list[ProviderInfo]:
    live = [
        ProviderInfo(
            source.name,
            "Limited" if type(source) is CareerPageSource else "Enabled",
            source.description,
        )
        for source in enabled_sources()
    ]
    requested = [
        "LinkedIn Jobs",
        "Talent Days",
        "EY",
        "PwC",
        "KPMG",
        "Accenture",
        "ING",
        "Santander",
        "PKO BP",
        "Pekao",
        "BNP Paribas",
        "Citi",
        "mBank",
        "Goldman Sachs",
        "JPMorgan",
        "NielsenIQ",
        "NBP",
        "GUS",
        "Polski Instytut Ekonomiczny",
    ]
    return live + [
        ProviderInfo(name, "Planned", "No stable public feed verified; safe provider stub only.")
        for name in requested
    ]
