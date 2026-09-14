"""Tests for whitespace-tolerant answer-choice matching.

Why: on 2026-09-11 a run of 3.3 lost five multiple-choice questions to 30s
click timeouts. None was a reasoning failure. ZyBooks renders inline maths as
MathML, one token per block element, so inner_text() returns "𝐴\nand\n𝐵" and
feeding that back as a has_text= STRING never matches: Playwright normalises
the element's text but takes the supplied string literally.
"""
import re

from zybooks_agent.interact import choice_matcher


def _matches(choice_text, rendered):
    m = choice_matcher(choice_text)
    return bool(m and m.search(rendered))


def test_matches_plain_text_unchanged():
    assert _matches("either mid-priced or high-priced",
                    "either mid-priced or high-priced")


def test_matches_across_mathml_newlines():
    """The exact shape that failed live: extracted with newlines, rendered
    inline (or vice versa). Both must match."""
    assert _matches("𝐴\nand\n𝐵", "𝐴 and 𝐵")
    assert _matches("𝐴 and 𝐵", "𝐴\nand\n𝐵")


def test_matches_the_live_failures_verbatim():
    for extracted in [
        "𝑃\n⁡\n(\n𝐴\nand\n𝐵\n)",
        "No, because \n𝐴\nor\n𝐶\n contains five outcomes.",
        "0.05\n∗\n0.10\n0.10\n=\n0.05",
        "𝑆\n = {0.29, 0.35, 0.15, 0.12, 0.06, 0.02, 0.01}",
    ]:
        collapsed = " ".join(extracted.split())
        assert _matches(extracted, collapsed), extracted


def test_regex_metacharacters_in_choices_are_escaped():
    """Choices legitimately contain ( ) * | . + — none may act as syntax."""
    assert _matches("𝑃(𝐴|𝐵) = 0.5", "𝑃(𝐴|𝐵) = 0.5")
    assert not _matches("𝑃(𝐴|𝐵) = 0.5", "𝑃 𝐴 𝐵 = 0.5")
    assert _matches("0.05 ∗ 0.10", "0.05 ∗ 0.10")


def test_still_discriminates_between_different_choices():
    """Tolerating whitespace must not make everything match everything."""
    assert not _matches("mid-priced and high-priced",
                        "either mid-priced or high-priced")
    assert not _matches("𝐴 and 𝐵", "𝐴 or 𝐵")


def test_empty_text_yields_no_matcher():
    """None means 'do not filter', which the caller must handle rather than
    silently matching every choice on the page."""
    assert choice_matcher("") is None
    assert choice_matcher("   \n ") is None


def test_empty_choice_never_clicks_an_arbitrary_row():
    """has_text=None is 'no filter' in Playwright, which would match every
    choice and click whichever came first, submitting an answer nobody chose."""
    import pytest
    from zybooks_agent.config import Config
    from zybooks_agent.interact import submit_multiple_choice_in

    cfg = Config(allowed_chapter_codes=["3.3"], deepseek_api_key=None,
                 deepseek_base_url="", db_path=":memory:")
    # In scope on purpose: this test is about the empty-text refusal, and the
    # scope guard deliberately runs FIRST, so an out-of-scope fake would raise
    # ScopeError and prove nothing about choice_text.
    with pytest.raises(ValueError, match="empty choice_text"):
        submit_multiple_choice_in(_FakeContainer(3), "3.3", cfg, "")


# The write helpers now resolve scope from the page they are about to write
# to, so a fake container must expose one. `.page` is what Playwright Locators
# expose, and it is what assert_page_in_scope reaches for.
_BOOK = "https://learn.zybooks.com/zybook/RUTGERS01:198:439Fall2026"
IN_SCOPE = f"{_BOOK}/chapter/3/section/3"      # 3.3, matches _cfg()
OUT_OF_SCOPE = f"{_BOOK}/chapter/9/section/9"  # 9.9


class _FakePage:
    def __init__(self, url=IN_SCOPE): self.url = url


class _FakeRows:
    def __init__(self, n): self.n=n; self.clicked=None
    def count(self): return self.n
    def nth(self, i):
        self.clicked=i
        return self
    def click(self): pass


class _FakeContainer:
    def __init__(self, n, url=IN_SCOPE): self.rows=_FakeRows(n); self.page=_FakePage(url)
    def locator(self, sel): return self.rows


def _cfg():
    from zybooks_agent.config import Config
    return Config(allowed_chapter_codes=["3.3"], deepseek_api_key=None,
                  deepseek_base_url="", db_path=":memory:")


def test_clicks_the_choice_at_the_given_index():
    """Position is the reliable link between extraction and clicking: a
    MathML row's innerText ('𝐴\\nand\\n𝐵') and its textContent ('AandB') are
    different strings, so no text matcher can bridge them."""
    from zybooks_agent.interact import submit_multiple_choice_at
    c = _FakeContainer(3)
    submit_multiple_choice_at(c, "3.3", _cfg(), 2)
    assert c.rows.clicked == 2


def test_rejects_an_out_of_range_choice_index():
    """Clicking nth() past the end silently does nothing in Playwright, which
    would log an answer that was never submitted."""
    import pytest
    from zybooks_agent.interact import submit_multiple_choice_at
    for bad in (3, -1):
        with pytest.raises(IndexError):
            submit_multiple_choice_at(_FakeContainer(3), "3.3", _cfg(), bad)


def test_index_click_still_honours_the_scope_guard():
    """The non-negotiable property must hold on the new path too.

    Rewritten 2026-09-13 (#2): this used to pass "9.9" as the chapter_code
    ARGUMENT, which proved only that a bad string was rejected — the browser
    could have been anywhere. The scope now comes from the page, so the fake
    is what must be out of scope, and chapter_code is deliberately the
    in-scope value to prove the argument no longer gates anything."""
    import pytest
    from zybooks_agent.config import ScopeError
    from zybooks_agent.interact import submit_multiple_choice_at
    c = _FakeContainer(3, url=OUT_OF_SCOPE)
    with pytest.raises(ScopeError):
        submit_multiple_choice_at(c, "3.3", _cfg(), 0)
    assert c.rows.clicked is None, "refused after clicking, which is no refusal"


class _FakeRow:
    def __init__(self, n=1): self.n=n; self.clicked=False
    def count(self): return self.n
    @property
    def first(self): return self
    def click(self): self.clicked=True


class _FakeIdContainer:
    """Records the selector it was asked for, so a test can assert the real
    CSS is used rather than a text match."""
    def __init__(self, found=True, url=IN_SCOPE):
        self.selector=None; self.row=_FakeRow(1 if found else 0); self.page=_FakePage(url)
    def locator(self, sel):
        self.selector=sel
        return self.row


def test_clicks_by_label_id_using_a_real_selector():
    from zybooks_agent.interact import submit_multiple_choice_by_label_id
    c=_FakeIdContainer()
    submit_multiple_choice_by_label_id(c, "3.3", _cfg(), "c29c453d-6afd")
    assert 'input[aria-labelledby="c29c453d-6afd"]' in c.selector
    assert c.row.clicked


def test_missing_label_id_is_refused_rather_than_guessed():
    import pytest
    from zybooks_agent.interact import submit_multiple_choice_by_label_id
    with pytest.raises(ValueError):
        submit_multiple_choice_by_label_id(_FakeIdContainer(), "3.3", _cfg(), "")


def test_unmatched_label_id_raises_instead_of_clicking_nothing():
    """Playwright silently no-ops on an empty locator, which would log an
    answer that was never submitted."""
    import pytest
    from zybooks_agent.interact import submit_multiple_choice_by_label_id
    with pytest.raises(LookupError):
        submit_multiple_choice_by_label_id(_FakeIdContainer(found=False), "3.3", _cfg(), "abc")


def test_label_id_click_honours_the_scope_guard():
    """See test_index_click_still_honours_the_scope_guard — the page is the
    subject now, not the argument."""
    import pytest
    from zybooks_agent.config import ScopeError
    from zybooks_agent.interact import submit_multiple_choice_by_label_id
    c = _FakeIdContainer(url=OUT_OF_SCOPE)
    with pytest.raises(ScopeError):
        submit_multiple_choice_by_label_id(c, "3.3", _cfg(), "abc")
    assert not c.row.clicked, "refused after clicking, which is no refusal"
