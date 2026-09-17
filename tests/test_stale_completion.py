"""Tests that a question's completion chevron cannot answer for an attempt
it predates.

Why this file exists: on 2026-09-17 section 3.2 was re-run after already
being at full participation credit from 09-13. Every question's chevron was
therefore already set BEFORE the agent clicked anything, so:

  * wait_for_feedback_in() won its race instantly against a chevron that was
    already in the DOM, and never waited for THIS attempt to be graded
    (326ms/question vs ~900ms on fresh sections), and
  * read_result_in() read an unrendered .zb-explanation, fell through to the
    is_completed_in() fallback, and returned "correct".

Sixteen answers the user watched ZyBooks mark Incorrect on screen were logged
as correct with attempts=1, and the retry loop broke on that "correct"
without ever trying a second choice. Pre-existing credit is not evidence
about the attempt just made.
"""
from zybooks_agent.evaluator import (
    is_completed_in,
    read_result_in,
    wait_for_feedback_in,
)


class FakeLocator:
    def __init__(self, items=(), text="", attrs=None, children=None):
        self._items = list(items)
        self._text = text
        self._attrs = attrs or {}
        self._children = children or {}

    def count(self):
        return len(self._items)

    @property
    def first(self):
        return self._items[0] if self._items else self

    def inner_text(self):
        return self._text

    def get_attribute(self, name):
        return self._attrs.get(name)

    def locator(self, selector):
        return self._children.get(selector, FakeLocator())


def _container(explanation=None, completed=False):
    """A .question-set-question whose explanation panel and chevron are set
    independently, so "graded this attempt" and "credited earlier" can be
    posed as the separate facts they are."""
    chevron = FakeLocator(
        items=[FakeLocator(attrs={"aria-label": "Question completed"})],
        attrs={"aria-label": "Question completed"},
    ) if completed else FakeLocator()
    return FakeLocator(children={
        ".zb-explanation": explanation if explanation is not None else FakeLocator(),
        ".question-chevron.zb-chevron": chevron,
    })


class RecordingContainer(FakeLocator):
    """Captures the selector wait_for_feedback_in actually waits on."""

    def __init__(self):
        super().__init__()
        self.waited_on = None

    def locator(self, selector):
        self.waited_on = selector
        return FakeLocator(items=[FakeLocator()])


# --- the regression the chevron fallback was originally added for ---------

def test_fresh_question_completing_silently_still_reads_correct():
    """3.1.14 Q3: some participation MC completes on the first click with
    .zb-explanation left empty. That fallback must survive this fix."""
    assert read_result_in(_container(completed=True), was_completed_before=False) == "correct"


# --- the 2026-09-17 bug --------------------------------------------------

def test_already_completed_question_does_not_report_correct():
    """The chevron was set before this attempt, so it says nothing about it."""
    assert read_result_in(_container(completed=True), was_completed_before=True) == "unknown"


def test_incorrect_verdict_beats_prior_credit():
    """A real verdict from THIS attempt still wins over the chevron — the
    wrong answer must be reported as wrong so the retry loop keeps going."""
    explanation = FakeLocator(
        items=[FakeLocator(attrs={"class": "zb-explanation has-explanation incorrect"})],
        attrs={"class": "zb-explanation has-explanation incorrect"},
        text="Incorrect",
    )
    assert read_result_in(
        _container(explanation=explanation, completed=True), was_completed_before=True
    ) == "incorrect"


def test_correct_verdict_is_still_read_on_a_recredited_question():
    explanation = FakeLocator(
        items=[FakeLocator(attrs={"class": "zb-explanation has-explanation correct"})],
        attrs={"class": "zb-explanation has-explanation correct"},
        text="Correct",
    )
    assert read_result_in(
        _container(explanation=explanation, completed=True), was_completed_before=True
    ) == "correct"


def test_default_preserves_old_behaviour_for_callers_that_do_not_pass_the_flag():
    assert read_result_in(_container(completed=True)) == "correct"


# --- the instant-return half of the same bug -----------------------------

def test_wait_drops_the_chevron_from_the_race_when_already_complete():
    c = RecordingContainer()
    wait_for_feedback_in(c, was_completed_before=True)
    assert "question-chevron" not in c.waited_on
    assert ".zb-explanation.has-explanation" in c.waited_on


def test_wait_keeps_the_chevron_in_the_race_on_a_fresh_question():
    c = RecordingContainer()
    wait_for_feedback_in(c, was_completed_before=False)
    assert "question-chevron" in c.waited_on


# --- the precondition the skip in run_page depends on --------------------

def test_is_completed_in_detects_prior_credit():
    assert is_completed_in(_container(completed=True)) is True
    assert is_completed_in(_container(completed=False)) is False
