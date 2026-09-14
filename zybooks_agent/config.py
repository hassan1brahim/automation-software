"""Central config + the scope guard.

The demo sandbox lives on the same ZyBooks account as real graded coursework,
so the one thing this module must get right is: nothing in this project may
touch a chapter/section outside ALLOWED_CHAPTER_CODES. interact.py checks
this before every write action (select, type, click-submit); it is not
optional and it is not overridable from a CLI flag.
"""
import os
import re
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _parse_chapter_codes(raw: str) -> frozenset[str]:
    return frozenset(code.strip() for code in raw.split(",") if code.strip())


@dataclass(frozen=True)
class Config:
    zybooks_email: str = os.getenv("ZYBOOKS_EMAIL", "")
    zybooks_password: str = os.getenv("ZYBOOKS_PASSWORD", "")
    allowed_chapter_codes: frozenset[str] = field(
        default_factory=lambda: _parse_chapter_codes(os.getenv("ALLOWED_CHAPTER_CODES", ""))
    )
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_base_url: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    db_path: str = os.getenv("DB_PATH", "./logs/attempts.db")

    def __post_init__(self):
        if not self.allowed_chapter_codes:
            raise RuntimeError(
                "ALLOWED_CHAPTER_CODES is empty. Refusing to start — the agent "
                "must have an explicit sandbox scope before it can touch ZyBooks."
            )


class ScopeError(RuntimeError):
    """Raised when the agent would act outside the approved sandbox chapters."""


def assert_in_scope(chapter_code: str, cfg: Config) -> None:
    if chapter_code not in cfg.allowed_chapter_codes:
        raise ScopeError(
            f"Chapter {chapter_code!r} is not in ALLOWED_CHAPTER_CODES "
            f"({sorted(cfg.allowed_chapter_codes)}). Refusing to interact."
        )


CONFIG = None  # lazily constructed via get_config() so import doesn't require a .env


def get_config() -> Config:
    global CONFIG
    if CONFIG is None:
        CONFIG = Config()
    return CONFIG


# The section identity ZyBooks itself uses to address a page, e.g.
# https://learn.zybooks.com/zybook/<book>/chapter/3/section/1 -> "3.1".
# The URL is the identity source rather than a DOM header because it is the
# same string the platform routes on, it survives SPA navigation (pushState
# updates page.url), and it needs no selector guess — every selector in this
# project is a confirmed-by-inspection placeholder, and a scope guard must not
# depend on one.
SECTION_URL_RE = re.compile(
    r"/zybook/(?P<book>[^/?#]+)/chapter/(?P<chapter>\d+)/section/(?P<section>\d+)"
)


def section_code_from_url(url: str) -> str | None:
    """Return "<chapter>.<section>" for a ZyBooks section URL, else None.

    None means "this URL does not identify a section", which callers must
    treat as out of scope — never as permission.
    """
    match = SECTION_URL_RE.search(url or "")
    if match is None:
        return None
    return f"{match.group('chapter')}.{match.group('section')}"


def assert_page_in_scope(target, cfg: Config) -> str:
    """Assert the page the agent is ABOUT TO WRITE TO is in the sandbox.

    This is the guard that matters. `assert_in_scope` validates a string the
    caller passed in — which is whatever was typed after --chapter, not where
    the browser actually is. The two diverge whenever the page moves without
    the orchestrator's say-so: a post-login redirect, an SPA re-render, a
    stale tab, a mistyped flag. In every one of those cases the argument check
    passes and the write lands somewhere it was never allowed to.

    Accepts a Page or a Locator (write helpers here take both) and returns the
    real section code, so callers can log where the write actually went
    instead of where they assumed it went.

    Fails CLOSED: an unparseable URL raises rather than falling through.
    """
    page = getattr(target, "page", target)
    url = getattr(page, "url", None)
    if not isinstance(url, str) or not url:
        raise ScopeError(
            "Refusing to interact: could not read the page URL, so the "
            "section being written to cannot be identified."
        )
    actual = section_code_from_url(url)
    if actual is None:
        raise ScopeError(
            f"Refusing to interact: {url!r} is not a ZyBooks section URL, so "
            f"the section being written to cannot be identified."
        )
    if actual not in cfg.allowed_chapter_codes:
        raise ScopeError(
            f"Refusing to interact: the browser is on section {actual!r}, "
            f"which is not in ALLOWED_CHAPTER_CODES "
            f"({sorted(cfg.allowed_chapter_codes)}). URL: {url}"
        )
    return actual
