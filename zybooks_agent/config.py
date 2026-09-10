"""Central config + the scope guard.

The demo sandbox lives on the same ZyBooks account as real graded coursework,
so the one thing this module must get right is: nothing in this project may
touch a chapter/section outside ALLOWED_CHAPTER_CODES. interact.py checks
this before every write action (select, type, click-submit); it is not
optional and it is not overridable from a CLI flag.
"""
import os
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
