"""Tests for read_completion_summary()'s failure signalling.

Why this file exists: on 2026-09-11 runs of sections 3.2 and 3.3 both printed
"ZyBooks completion summary (0 activities): {}" and exited 0 while seven
activities sat incomplete. The panel markup was simply absent from the page,
but an empty dict is also what a genuinely-unearned section would produce, so
a broken read was indistinguishable from a real zero and nobody noticed for
two whole sections. These lock in the distinction.
"""
import pytest

from zybooks_agent.evaluator import (
    CompletionSummaryUnavailable,
    read_completion_summary,
)


class FakeLocator:
    """Minimal stand-in for a Playwright Locator."""

    def __init__(self, items=(), text="", aria=None):
        self._items = list(items)
        self._text = text
        self._aria = aria

    def count(self):
        return len(self._items)

    def nth(self, i):
        return self._items[i]

    @property
    def first(self):
        return self._items[0] if self._items else self

    def click(self):
        pass

    def inner_text(self):
        return self._text

    def get_attribute(self, _name):
        return self._aria

    def locator(self, selector):
        return self._children.get(selector, FakeLocator())


class FakeSection(FakeLocator):
    def __init__(self, header, labels):
        super().__init__()
        self._children = {
            ".activity-type-header": FakeLocator(text=header),
            ".activity-completion": FakeLocator(
                items=[FakeLocator(aria=a) for a in labels]
            ),
        }


class FakePage:
    def __init__(self, sections=(), has_expand_button=True):
        self._sections = list(sections)
        self._has_button = has_expand_button
        self.waited = 0
        self.evaluated = []

    def evaluate(self, script):
        # The cookie-banner removal; recorded so a test can assert it ran.
        self.evaluated.append(script)

    def get_by_role(self, _role, name=None):
        return FakeLocator(items=[FakeLocator()] if self._has_button else [])

    def wait_for_timeout(self, ms):
        self.waited += ms

    def locator(self, selector):
        if selector == ".activity-type-info-container":
            return FakeLocator(items=self._sections)
        return FakeLocator()


def test_reads_earned_and_possible_per_activity():
    page = FakePage([FakeSection("Participation activities",
                                 ["3.3.1 1 out of 1", "3.3.2 0 out of 2"])])
    assert read_completion_summary(page) == {
        "3.3.1": {"earned": 1, "possible": 1, "type": "participation"},
        "3.3.2": {"earned": 0, "possible": 2, "type": "participation"},
    }


def test_separates_challenge_from_participation():
    page = FakePage([
        FakeSection("Participation activities", ["3.3.1 1 out of 1"]),
        FakeSection("Challenge activities", ["3.3.9 0 out of 3"]),
    ])
    got = read_completion_summary(page)
    assert got["3.3.1"]["type"] == "participation"
    assert got["3.3.9"]["type"] == "challenge"


def test_a_real_zero_is_still_returned_not_raised():
    """An activity worth points with none earned is DATA, not a failed read.
    This is the case the guard must not swallow."""
    page = FakePage([FakeSection("Participation activities", ["3.3.1 0 out of 1"])])
    assert read_completion_summary(page) == {
        "3.3.1": {"earned": 0, "possible": 1, "type": "participation"}
    }


def test_raises_when_the_panel_is_absent():
    """The live 3.2/3.3 case: no containers anywhere on the page."""
    page = FakePage(sections=[], has_expand_button=False)
    with pytest.raises(CompletionSummaryUnavailable) as e:
        read_completion_summary(page)
    assert "Completion details" in str(e.value)


def test_raises_when_containers_exist_but_no_labels_parse():
    """Panel present, aria-label format changed. Returning {} here would say
    'nothing earned' about a section whose record was simply unreadable."""
    page = FakePage([FakeSection("Participation activities",
                                 ["Activity 1 complete", None])])
    with pytest.raises(CompletionSummaryUnavailable) as e:
        read_completion_summary(page)
    assert "aria-label format has changed" in str(e.value)


def test_does_not_require_the_expand_button_when_already_expanded():
    """An absent button is not itself evidence of a broken read: the panel can
    already be open. Only an absent PANEL is."""
    page = FakePage([FakeSection("Participation activities", ["3.3.1 1 out of 1"])],
                    has_expand_button=False)
    assert read_completion_summary(page)["3.3.1"]["earned"] == 1


def test_removes_the_cookie_banner_before_reaching_for_the_panel():
    """The consent overlay sits above the expand control and swallows the
    click, costing a 30s timeout and then reading as 'no panel'. Confirmed
    live on 3.3 in a fresh context."""
    page = FakePage([FakeSection("Participation activities", ["3.3.1 1 out of 1"])])
    read_completion_summary(page)
    assert any("osano" in script for script in page.evaluated)


def test_challenge_only_panel_still_parses():
    """This zybook's panel lists Challenge rows chapter-wide and no
    participation rows at all. That is real data, not a failed read: the
    caller decides it verifies nothing about participation work."""
    page = FakePage([FakeSection("Challenge activities", ["3.3.1 0 out of 3"])])
    got = read_completion_summary(page)
    assert got == {"3.3.1": {"earned": 0, "possible": 3, "type": "challenge"}}
