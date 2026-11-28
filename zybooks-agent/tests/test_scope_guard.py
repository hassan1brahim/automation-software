"""Issue #2: the scope guard must read the page, not the caller's argument.

The regression these lock down is not "a bad --chapter is rejected" — the old
guard already did that. It is "the browser moved and the write still landed",
which the old guard could not see at all.
"""
import ast
import inspect
import pathlib

import pytest

from zybooks_agent import interact
from zybooks_agent.config import (
    Config, ScopeError, assert_in_scope, assert_page_in_scope,
    section_code_from_url,
)

SANDBOX = frozenset({"3.1", "3.2", "3.3"})


def cfg() -> Config:
    return Config(allowed_chapter_codes=SANDBOX)


class FakePage:
    def __init__(self, url):
        self.url = url


class FakeLocator:
    """Playwright Locators expose .page; the write helpers take both."""
    def __init__(self, page):
        self.page = page


BOOK = "https://learn.zybooks.com/zybook/RUTGERS01:198:439Fall2026"


class TestSectionCodeFromUrl:
    @pytest.mark.parametrize("url,expected", [
        (f"{BOOK}/chapter/3/section/1", "3.1"),
        (f"{BOOK}/chapter/3/section/1?foo=bar#frag", "3.1"),
        (f"{BOOK}/chapter/12/section/10", "12.10"),
        (f"{BOOK}/chapter/2/section/1", "2.1"),
    ])
    def test_parses_section_urls(self, url, expected):
        assert section_code_from_url(url) == expected

    @pytest.mark.parametrize("url", [
        "https://learn.zybooks.com/library",
        f"{BOOK}/chapter/3",
        "https://example.com/",
        "",
        None,
    ])
    def test_returns_none_for_anything_that_is_not_a_section(self, url):
        assert section_code_from_url(url) is None


class TestAssertPageInScope:
    def test_allows_a_page_inside_the_sandbox_and_returns_the_real_code(self):
        assert assert_page_in_scope(FakePage(f"{BOOK}/chapter/3/section/1"), cfg()) == "3.1"

    def test_accepts_a_locator_by_resolving_its_page(self):
        loc = FakeLocator(FakePage(f"{BOOK}/chapter/3/section/2"))
        assert assert_page_in_scope(loc, cfg()) == "3.2"

    def test_refuses_a_page_outside_the_sandbox(self):
        with pytest.raises(ScopeError, match="2.1"):
            assert_page_in_scope(FakePage(f"{BOOK}/chapter/2/section/1"), cfg())

    @pytest.mark.parametrize("url", ["https://learn.zybooks.com/library", "", None])
    def test_fails_closed_when_the_section_cannot_be_identified(self, url):
        with pytest.raises(ScopeError):
            assert_page_in_scope(FakePage(url), cfg())

    def test_fails_closed_when_there_is_no_url_at_all(self):
        with pytest.raises(ScopeError):
            assert_page_in_scope(object(), cfg())


class TestTheIssue2Regression:
    """The caller's belief and the browser's location disagree."""

    URL_OUT_OF_SCOPE = f"{BOOK}/chapter/2/section/1"
    TYPED_IN_SCOPE = "3.1"

    def test_the_old_argument_guard_passes_this(self):
        # Exactly why 219 rows could be written to 2.1 while --chapter said 3.1.
        assert_in_scope(self.TYPED_IN_SCOPE, cfg())

    def test_the_page_guard_catches_it(self):
        with pytest.raises(ScopeError, match="not in ALLOWED_CHAPTER_CODES"):
            assert_page_in_scope(FakePage(self.URL_OUT_OF_SCOPE), cfg())

    def test_the_error_names_the_section_actually_open(self):
        with pytest.raises(ScopeError) as e:
            assert_page_in_scope(FakePage(self.URL_OUT_OF_SCOPE), cfg())
        assert "2.1" in str(e.value) and self.URL_OUT_OF_SCOPE in str(e.value)


class TestEveryWriteHelperIsGuarded:
    """Structural: in interact.py, taking `cfg` means you write to the page,
    and every writer must check the page first. This is what catches a NEW
    write helper (PR #1 adds two) landing without a guard."""

    @staticmethod
    def _write_helpers():
        tree = ast.parse(pathlib.Path(inspect.getfile(interact)).read_text())
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                args = [a.arg for a in node.args.args]
                if "cfg" in args:
                    yield node

    def test_there_are_write_helpers_to_check(self):
        assert len(list(self._write_helpers())) >= 7

    def test_each_one_calls_the_page_guard(self):
        unguarded = [
            n.name for n in self._write_helpers()
            if not any(
                isinstance(c, ast.Call) and getattr(c.func, "id", None) == "assert_page_in_scope"
                for c in ast.walk(n)
            )
        ]
        assert unguarded == [], f"write helpers with no page-based scope guard: {unguarded}"

    def test_no_write_helper_still_relies_on_the_argument_guard(self):
        offenders = [
            n.name for n in self._write_helpers()
            if any(
                isinstance(c, ast.Call) and getattr(c.func, "id", None) == "assert_in_scope"
                for c in ast.walk(n)
            )
        ]
        assert offenders == [], f"still gating on the caller's argument: {offenders}"


class TestItRefusesBeforeTouchingTheDom:
    """A guard that raises after the click has already happened is no guard.
    These drive the real interact.py helpers with a page that has drifted
    out of the sandbox, and assert nothing on the page was touched."""

    class Tripwire:
        """Chainable stand-in for a Page/Locator that records every attribute
        reached for, so any DOM work shows up in `touched`."""
        def __init__(self, url):
            object.__setattr__(self, "url", url)
            object.__setattr__(self, "touched", [])
            object.__setattr__(self, "page", self)

        def __getattr__(self, name):
            self.touched.append(name)
            return self

        def __call__(self, *args, **kwargs):
            return self

    DRIFTED = f"{BOOK}/chapter/2/section/1"

    def test_submit_short_answer_in_refuses_without_filling(self):
        target = self.Tripwire(self.DRIFTED)
        with pytest.raises(ScopeError):
            interact.submit_short_answer_in(target, "3.1", cfg(), "some answer")
        assert target.touched == []

    def test_submit_multiple_choice_refuses_without_clicking(self):
        page = self.Tripwire(self.DRIFTED)
        with pytest.raises(ScopeError):
            interact.submit_multiple_choice(page, "3.1", cfg(), "choice A")
        assert page.touched == []

    def test_it_does_proceed_when_the_page_is_in_scope(self):
        """Same call, in-scope page: the guard must not be blocking everything."""
        target = self.Tripwire(f"{BOOK}/chapter/3/section/1")
        interact.submit_short_answer_in(target, "3.1", cfg(), "some answer")
        assert "locator" in target.touched
