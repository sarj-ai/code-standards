from collections.abc import Iterator
from dataclasses import dataclass
import re
from typing import Final, NewType

from pydantic import BaseModel, ConfigDict, Field


_CLOUD_BUILD_VALUE_BYTES: Final = 4_000
_SUBJECT_BYTES: Final = 400
MAXIMUM_MESSAGE_BYTES: Final = _CLOUD_BUILD_VALUE_BYTES - _SUBJECT_BYTES

_MINIMUM_PROSE_BYTES: Final = 1_000
_NOTICE_BYTES: Final = 150

_RATING: Final = "low|small|medium|good|decent|n/a"
_CATEGORIES: Final = "alignment|impact|verification|rollback cost|error detection"
_PASSED: Final = "goal|scope|correctness|regressions|tests|verification|operational safety|rollback"
_CARD_SEPARATOR: Final = r"(?:[:*]+(?:[ \t]+\**)?|[ \t]\|[ \t]\**)"
_RATING_LINE = re.compile(
    r"\**(?:low|medium)\**|\| category \| verdict \||\|(?: ?:?-+:? ?\|)+"
    rf"|(?:[-*] |\| )?\**(?:(?:merge risk|overall){_CARD_SEPARATOR}(?:low|medium)"
    rf"|(?:{_CATEGORIES}|collisions|coverage|operational risk){_CARD_SEPARATOR}(?:{_RATING}|thorough)"
    rf"|(?:{_PASSED})(?: / (?:{_PASSED}))?{_CARD_SEPARATOR}(?:good|pass)"
    rf"|promotion prerequisites{_CARD_SEPARATOR}none\.?)\**(?:[ \t]*[✅👀])?(?:[ \t]*\|)?",
    re.IGNORECASE,
)
_RESULTS_TABLE = re.compile(
    r"\|(?![^|\n]*risk)[^|\n]*\|[ \t]*before[ \t]*\|[ \t]*after[ \t]*\|.*(?:\n\|.*)+", re.IGNORECASE
)


def _score(labels: str) -> str:
    return rf"(?i:(?:- )?\**(?:{labels})[:*]*[ \t]+(?:{_RATING})\**(?:[ \t]*[✅👀])?[ \t]*$)"


_RISK_CARD = re.compile(rf"{_score('merge risk')}(?:\n+{_score(_CATEGORIES)})*", re.MULTILINE)
_CODE_OR_NOISE = re.compile(
    r"(?P<fence>^ {0,3}(?P<mark>`{3,}|~{3,})(?P<language>[^\n`]*)\n.*?(?:^ {0,3}(?P=mark)[`~]*[ \t]*$|\Z))"
    r"|(?P<inline>`[^`\n]+`)|<!--(?:(?!<!--|-->).)*-->"
    rf"|^{_RISK_CARD.pattern}(?=\n?\Z|\n\n(?!\n*[ \t]*(?i:(?:[-*+] )?\**(?:{_CATEGORIES})\b)))",
    re.MULTILINE | re.DOTALL,
)
_BOT_FOOTER = re.compile(r"^<!-- codesmith:footer -->.*?(?:^<!-- /codesmith:footer -->|\Z)", re.MULTILINE | re.DOTALL)
_FENCE_LINE = re.compile(r"[ \t]*(?:```[^`]*|~~~.*)$")
_HEADING = re.compile(r"#{1,6}[ \t]+(?P<title>\S.*)$")
_IMAGE = re.compile(r"!\[[^\]\n]{0,300}\]\([^)\n]{0,1000}\)|<img\b[^>\n]{0,1000}>")
_GENERATED = re.compile(r"^(?:🤖 )?Generated with \[?Claude Code\b.*$", re.MULTILINE)
_EMPTY_ANSWER = re.compile(r"[-*\s]*(?:none|n/?a|not applicable)[.*\s]*", re.IGNORECASE)
_TRAILER = re.compile(
    r"(?:[A-Za-z]+(?:-[A-Za-z]+)*-(?:by|id|session)|BREAKING[ -]CHANGE): \S"
    r"|(?:Refs|Closes|Fixes|Resolves|Linear|Ticket)(?:: \S| (?:#|[A-Z]+-)\d+[.\s]*$)",
    re.IGNORECASE | re.MULTILINE,
)
_CO_AUTHOR = re.compile(r"co-authored-by: .*<(?P<email>[^>]+)>", re.IGNORECASE)
_RISK_TITLE: Final = "merge risk"
_LEAD_TITLES: Final = frozenset({"what & why", "what and why", "summary", "what", "change"})
_REVIEW_ONLY_TITLES: Final = frozenset(
    {"scope accounting", "design and visual evidence", "screenshots", "diagram", "checklist"}
)


_GitEmail = NewType("_GitEmail", str)


class _GitHubRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class _PullRequestAuthor(_GitHubRecord):
    login: str


class _CommitAuthor(_GitHubRecord):
    login: str | None = None
    name: str
    email: _GitEmail


class _Commit(_GitHubRecord):
    message_body: str = Field(alias="messageBody")
    authors: tuple[_CommitAuthor, ...]


class PullRequestText(_GitHubRecord):
    author: _PullRequestAuthor
    body: str
    commits: tuple[_Commit, ...]


@dataclass(frozen=True, slots=True)
class _Section:
    title: str
    text: str


def squash_message(pull_request: PullRequestText) -> str:
    body = _clean(pull_request.body)
    sections = tuple(_sections(body.removesuffix(_footer(body))))
    prose = "\n\n".join(section.text for section in sections)
    if not prose:
        return ""
    trailers = tuple(_unique_trailers((*_commit_trailers(pull_request), *_trailers(body))))
    prose = _without_duplicate_session_link(prose, trailers)
    room = MAXIMUM_MESSAGE_BYTES - len("\n".join(trailers).encode())
    kept = _shortened(prose, sections, max(room, _MINIMUM_PROSE_BYTES))
    missing = "\n".join(trailer for trailer in trailers if f"\n{trailer}\n" not in f"\n{kept}\n")
    return "\n\n".join(part for part in (kept, missing) if part) + "\n"


def _without_duplicate_session_link(prose: str, trailers: tuple[str, ...]) -> str:
    before, _, link = prose.rpartition("\n\n")
    if (
        not re.fullmatch(r"https://claude\.ai/code/session_[a-zA-Z0-9]+", link)
        or f"Claude-Session: {link}" not in trailers
        or "https://claude.ai/code/session_" in before
        or not _complete_prose(before)
    ):
        return prose
    return before if _CODE_OR_NOISE.sub(_without_fence, prose).endswith(link) else prose


def _complete_prose(text: str) -> bool:
    return bool(text) and not text.rstrip("*_").endswith(":") and not _footer(text) and _section("", text) == text


def _clean(text: str) -> str:
    text = _BOT_FOOTER.sub("", text.replace("\r\n", "\n"))
    text = _GENERATED.sub("", _CODE_OR_NOISE.sub(_without_noise, text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _without_noise(match: re.Match[str]) -> str:
    if match["inline"] is not None:
        return match["inline"]
    fence = match["fence"]
    return "" if fence is None or match["language"].strip() == "mermaid" else fence


def _footer(text: str) -> str:
    paragraphs = text.split("\n\n")
    start = len(paragraphs)
    while start and _TRAILER.match(paragraphs[start - 1]) and "```" not in paragraphs[start - 1]:
        start -= 1
    return "\n\n".join(paragraphs[start:])


def _trailers(text: str) -> Iterator[str]:
    trailer = ""
    for line in (*_CODE_OR_NOISE.sub(_without_fence, text).split("\n"), ""):
        starts = _TRAILER.match(line) is not None
        if trailer and (starts or not line.strip()):
            yield trailer
            trailer = ""
        if starts or trailer:
            trailer = f"{trailer}\n{line.rstrip()}".strip()


def _without_fence(match: re.Match[str]) -> str:
    return "" if match["fence"] is not None else match.group()


def _sections(body: str) -> Iterator[_Section]:
    title = ""
    lines: list[str] = []
    in_fence = False
    for line in body.split("\n"):
        if _FENCE_LINE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading is None:
            lines.append(line)
            continue
        yield from _rendered(title, "\n".join(lines))
        title, lines = heading["title"].strip("#*_: \t"), []
    yield from _rendered(title, "\n".join(lines))


def _rendered(title: str, content: str) -> Iterator[_Section]:
    results_only = title.casefold() == _RISK_TITLE and _RESULTS_TABLE.fullmatch(content.strip())
    shown_title = "" if results_only else title
    if text := _section(shown_title, content):
        yield _Section(shown_title, text)


def _section(title: str, content: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", _IMAGE.sub("", content)).strip().removesuffix("\n---").strip("\n")
    name = title.casefold()
    rating_card = name == _RISK_TITLE and all(
        not line or _RATING_LINE.fullmatch(line) for line in map(str.strip, text.split("\n"))
    )
    if not text or text == "---" or _EMPTY_ANSWER.fullmatch(text) or name in _REVIEW_ONLY_TITLES or rating_card:
        return ""
    return text if not title or name in _LEAD_TITLES else f"{title}:\n{text}"


def _commit_trailers(pull_request: PullRequestText) -> Iterator[str]:
    for commit in pull_request.commits:
        yield from _trailers(_clean(commit.message_body))
        for author in commit.authors:
            opened_it = bool(author.login) and author.login == pull_request.author.login
            if author.name and author.email and not opened_it and not author.name.endswith("[bot]"):
                yield f"Co-authored-by: {author.name} <{author.email}>"


def _unique_trailers(trailers: tuple[str, ...]) -> Iterator[str]:
    seen: set[str] = set()
    for trailer in trailers:
        co_author = _CO_AUTHOR.match(trailer)
        key = (co_author["email"] if co_author else trailer).casefold()
        if key not in seen:
            seen.add(key)
            yield trailer


def _shortened(prose: str, sections: tuple[_Section, ...], maximum_bytes: int) -> str:
    if len(prose.encode()) <= maximum_bytes:
        return prose
    kept = _whole_paragraphs(prose, maximum_bytes - _NOTICE_BYTES)
    return f"{kept}\n\n{_notice(_cut_titles(sections, kept))}"


def _cut_titles(sections: tuple[_Section, ...], kept: str) -> Iterator[str]:
    end = 0
    for section in sections:
        end += len(section.text)
        if end > len(kept) and section.title and section.title.casefold() not in _LEAD_TITLES:
            yield section.title
        end += len("\n\n")


def _notice(cut_titles: Iterator[str]) -> str:
    notice = "(Shortened: the pull request has the rest.)"
    named = ""
    for title in dict.fromkeys(cut_titles):
        names = f"{named}; {title}" if named else title
        longer = f"(Shortened: the pull request has the rest, including {names}.)"
        if len(longer.encode()) <= _NOTICE_BYTES - len("\n\n"):
            notice, named = longer, names
    return notice


def _whole_paragraphs(prose: str, maximum_bytes: int) -> str:
    kept = ""
    for paragraph in prose.split("\n\n"):
        longer = f"{kept}\n\n{paragraph}" if kept else paragraph
        if len(longer.encode()) > maximum_bytes:
            cut = longer.encode()[:maximum_bytes].decode(errors="ignore")
            return kept or cut.rpartition(" ")[0] or cut
        kept = longer
    return kept
