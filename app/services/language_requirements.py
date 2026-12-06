from __future__ import annotations

import re
from collections.abc import Iterator

DECLARED_LANGUAGES_KEY = "_declared_required_languages"
LANGUAGE_MISMATCH_KEY = "_language_mismatch"

LANGUAGES = {
    "polish": ("polski", r"polish|polsk\w*"),
    "english": ("angielski", r"english|angielsk\w*"),
    "french": ("francuski", r"french|francusk\w*|français"),
    "german": ("niemiecki", r"german|niemieck\w*|deutsch"),
    "spanish": ("hiszpański", r"spanish|hiszpańsk\w*|español"),
    "italian": ("włoski", r"italian|włosk\w*|italiano"),
    "dutch": ("niderlandzki", r"dutch|niderlandzk\w*|holendersk\w*"),
    "portuguese": ("portugalski", r"portuguese|portugalsk\w*"),
    "czech": ("czeski", r"czech|czesk\w*"),
    "slovak": ("słowacki", r"slovak|słowack\w*"),
    "swedish": ("szwedzki", r"swedish|szwedzk\w*"),
    "norwegian": ("norweski", r"norwegian|norwesk\w*"),
    "danish": ("duński", r"danish|duńsk\w*"),
    "finnish": ("fiński", r"finnish|fińsk\w*"),
    "hungarian": ("węgierski", r"hungarian|węgiersk\w*"),
    "romanian": ("rumuński", r"romanian|rumuńsk\w*"),
    "ukrainian": ("ukraiński", r"ukrainian|ukraińsk\w*"),
    "russian": ("rosyjski", r"russian|rosyjsk\w*"),
    "greek": ("grecki", r"greek|greck\w*"),
    "turkish": ("turecki", r"turkish|tureck\w*"),
    "arabic": ("arabski", r"arabic|arabsk\w*"),
    "chinese": ("chiński", r"chinese|mandarin|chińsk\w*|mandaryńsk\w*"),
    "japanese": ("japoński", r"japanese|japońsk\w*"),
    "korean": ("koreański", r"korean|koreańsk\w*"),
    "hebrew": ("hebrajski", r"hebrew|hebrajsk\w*"),
}
_LANGUAGE = re.compile(
    r"\b(?:" + "|".join(f"(?P<{code}>{forms})" for code, (_, forms) in LANGUAGES.items()) + r")\b",
    re.I,
)
_LEVEL = r"(?:A[12]|B[12]|C[12])\b\+?"
_LINK = re.compile(
    rf"\s*(?:\(?{_LEVEL}\)?\s*)?(?:,\s*)?"
    r"(?P<join>and/or|i/lub|and|i|oraz|or|lub|albo|bądź|/|&|,|\+)\s*",
    re.I,
)
_ALTERNATIVES = {"or", "lub", "albo", "bądź", "/", "and/or", "i/lub"}
_CLAUSE_BREAK = re.compile(r"[\n;!?•]+|(?<!\bj)(?<!\bjęz)\.(?=\s|$)", re.I)
_OPTIONAL = (
    r"(?:a )?nice[- ]to[- ]have|optional|preferred|a plus|(?:an? )?asset|(?:an? )?advantage|"
    r"(?:an? )?bonus|not required|non[- ]mandatory|mile widzian\w*|(?:dodatkowy[m]?\s+)?atut\w*|"
    r"dobrze widzian\w*|nie jest\s+wymagan\w*|niewymagan\w*"
)
_OPTIONAL_HEADING = re.compile(rf"^(?:{_OPTIONAL})[ \t]*(?:[:–-]|\r?\n)", re.I)
_OPTIONAL_BEFORE = re.compile(
    rf"\b(?:{_OPTIONAL})[\s:–-]*(?:(?:znajomość|knowledge of|język\w*|j\.)\s+)*$",
    re.I,
)
_OPTIONAL_AFTER = re.compile(
    rf"^[\s(–:-]*(?:{_LEVEL}\)?\s*)?(?:(?:is|are|jest|will be|would be|będzie)\s+)?"
    rf"(?:{_OPTIONAL})\b",
    re.I,
)
_TITLE_BEFORE = re.compile(
    r"\b(?:with(?:\s+(?:knowledge of|fluency in))?|ze?(?:\s+(?:językiem|j\.|jęz\.|"
    r"znajomością(?:\s+języka)?))?|język\w*|j\.|jęz\.)\s*$",
    re.I,
)
_TITLE_AFTER = re.compile(r"^(?:[ -]speaking|\s+speakers?|\s+language)\b", re.I)
_REQUIRED_BEFORE = re.compile(
    r"\b(?:fluen(?:t|cy)(?:\s+in)?|proficien(?:t|cy)(?:\s+in)?|"
    r"(?:knowledge|command)\s+of|must\s+(?:speak|know)|"
    r"required\s+languages?|languages?\s+required|wymagan\w*\s+(?:język\w*|j\.)|"
    r"(?:znajomoś[cć]\w*|biegł\w*)(?:\s+(?:znajomość|język\w*|j\.))*)[\s:–-]*$",
    re.I,
)
_REQUIRED_AFTER = re.compile(
    rf"^[\s(–:-]*(?:language\s+(?:skills\s+)?)?(?:(?:is|are|jest)\s+)?"
    rf"(?:required|mandatory|wymagan\w*|"
    rf"na poziomie|(?:level\s+)?{_LEVEL})\b",
    re.I,
)
_REQUIREMENTS_HEADING = re.compile(r"^(?:nasze wymagania|wymagania|requirements)\s*:", re.I)
_TITLE_TAG_END = re.compile(rf"^\s*(?:{_LEVEL}\s*)?(?:[)\]]|$)", re.I)


def _language_runs(text: str) -> Iterator[tuple[str, str, list[set[str]]]]:
    """Keep adjoining language alternatives together, with the text around the list."""
    matches = list(_LANGUAGE.finditer(text))
    index = 0
    previous_end = 0
    while index < len(matches):
        first = current = matches[index]
        groups = [{current.lastgroup}]
        index += 1
        while index < len(matches):
            following = matches[index]
            if not (link := _LINK.fullmatch(text[current.end() : following.start()])):
                break
            if link["join"].casefold() in _ALTERNATIVES:
                groups[-1].add(following.lastgroup)
            else:
                groups.append({following.lastgroup})
            current = following
            index += 1
        next_start = matches[index].start() if index < len(matches) else len(text)
        yield text[previous_end : first.start()], text[current.end() : next_start], groups
        previous_end = current.end()


def _required_in_text(text: str, *, explicit: bool = False) -> Iterator[set[str]]:
    for paragraph in re.split(r"\n\s*\n", text):
        if _OPTIONAL_HEADING.match(paragraph.lstrip()):
            continue
        in_requirements = explicit or bool(_REQUIREMENTS_HEADING.match(paragraph.lstrip()))
        for clause in _CLAUSE_BREAK.split(paragraph):
            for before, after, groups in _language_runs(clause.strip()):
                if _OPTIONAL_BEFORE.search(before) or _OPTIONAL_AFTER.match(after):
                    continue
                if (
                    _REQUIRED_BEFORE.search(before)
                    or _REQUIRED_AFTER.match(after)
                    or (in_requirements and not before.strip(" :-–") and not after.strip(" ."))
                ):
                    yield from groups


def title_language_groups(title: str) -> Iterator[set[str]]:
    for before, after, groups in _language_runs(title):
        if _OPTIONAL_BEFORE.search(before) or _OPTIONAL_AFTER.match(after):
            continue
        if (
            _TITLE_BEFORE.search(before)
            or _TITLE_AFTER.match(after)
            or (before.rstrip().endswith(("(", "[", "–", "-")) and _TITLE_TAG_END.match(after))
        ):
            yield from groups


def missing_language_requirements(
    title: str, description: str, requirements: str, declared: list[str], profile: list[str]
) -> list[str]:
    known = {
        match.lastgroup
        for entry in profile or ["Polish", "English"]
        if isinstance(entry, str)
        for match in _LANGUAGE.finditer(entry)
    }
    required = list(title_language_groups(title))
    for entry in declared:
        if isinstance(entry, str):
            for _, _, groups in _language_runs(entry):
                required.extend(groups)
    required.extend(_required_in_text(requirements, explicit=True))
    required.extend(_required_in_text(description))
    return sorted(
        {
            " lub ".join(sorted(LANGUAGES[code][0] for code in group))
            for group in required
            if not group & known
        }
    )
