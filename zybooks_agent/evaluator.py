"""Evaluation — read ZyBooks' own feedback after a submission.

CONFIRMED post-submission markup:

    <div aria-atomic="true" aria-live="polite"
         class="zb-explanation has-explanation correct" role="alert">
        <h3 class="message">Correct</h3>
        <div>...explanation body...</div>
    </div>

So the state class is literally "correct" / (presumed) "incorrect", appended
alongside "has-explanation" once ZyBooks has finished grading. Use
wait_for_feedback() instead of a fixed sleep — it waits on "has-explanation"
appearing, which is the actual signal, not a guessed delay.
"""
import re

from playwright.sync_api import Locator, Page


def read_result(page: Page) -> str:
    """Returns 'correct' | 'incorrect' | 'error' | 'unknown'."""
    explanation = page.locator(".zb-explanation")
    if explanation.count() > 0:
        classes = explanation.first.get_attribute("class") or ""
        # check "incorrect" before "correct" — "incorrect" contains "correct" as a substring
        if "incorrect" in classes:
            return "incorrect"
        if "correct" in classes:
            return "correct"

        # fall back to the feedback text itself, in case the state isn't a class
        text = explanation.first.inner_text().strip().lower()
        if text.startswith("incorrect"):
            return "incorrect"
        if text.startswith("correct"):
            return "correct"

    # CONFIRMED 2026-09-10 (3.1.14 Q3): some participation MC questions never
    # populate .zb-explanation at all — they complete on the first click with
    # no correct/incorrect text or class. The chevron flipping to "Question
    # completed" is the only remaining signal that credit was earned.
    if is_completed(page):
        return "correct"
    return "unknown"


def wait_for_feedback(page: Page, timeout_ms: int = 3000) -> None:
    """Block until ZyBooks has actually graded the submission, rather than
    guessing a sleep duration. Falls through silently on timeout — the
    caller's read_result() will just come back 'unknown', which is itself a
    useful logged outcome (error_type='browser').

    Also races against the completion chevron (see read_result's
    is_completed fallback) — a question that completes with no explanation
    text would otherwise always burn the full timeout for nothing."""
    try:
        page.locator(
            ".zb-explanation.has-explanation, "
            ".zb-chevron[aria-label='Question completed']"
        ).first.wait_for(timeout=timeout_ms)
    except Exception:
        pass


def extract_explanation_text(page: Page) -> str:
    explanation = page.locator(".zb-explanation")
    if explanation.count() == 0:
        return ""
    return explanation.first.inner_text().strip()


def is_completed_in(container: Locator) -> bool:
    """Container-scoped twin of is_completed — the per-question chevron is
    ".question-chevron" (vs. the page-level activity chevron used by
    is_completed), confirmed on 3.1.14 Q3's markup."""
    chevron = container.locator(".question-chevron.zb-chevron")
    if chevron.count() == 0:
        return False
    return (chevron.first.get_attribute("aria-label") or "") == "Question completed"


def read_result_in(container: Locator) -> str:
    """Container-scoped twin of read_result — .zb-explanation is a direct
    sibling of .question inside .question-set-question (confirmed markup),
    so scoping to the container correctly isolates one question's feedback
    from any others already answered on the same page."""
    explanation = container.locator(".zb-explanation")
    if explanation.count() > 0:
        classes = explanation.first.get_attribute("class") or ""
        if "incorrect" in classes:
            return "incorrect"
        if "correct" in classes:
            return "correct"
        text = explanation.first.inner_text().strip().lower()
        if text.startswith("incorrect"):
            return "incorrect"
        if text.startswith("correct"):
            return "correct"

    # CONFIRMED 2026-09-10 (3.1.14 Q3): clicking any choice can complete the
    # question instantly with .zb-explanation left empty — no correct/
    # incorrect text ever appears. Without this fallback the retry loop in
    # run_session.py burns every remaining choice on a question already
    # graded, and still logs "unknown" at the end. Falling back to the
    # chevron means: once ZyBooks marks it done, stop and take the credit.
    if is_completed_in(container):
        return "correct"
    return "unknown"


def wait_for_feedback_in(container: Locator, timeout_ms: int = 3000) -> None:
    """Races the explanation panel against the container-scoped completion
    chevron — see read_result_in's is_completed_in fallback for why a
    question can finish grading with no explanation text at all."""
    try:
        container.locator(
            ".zb-explanation.has-explanation, "
            ".question-chevron.zb-chevron[aria-label='Question completed']"
        ).first.wait_for(timeout=timeout_ms)
    except Exception:
        pass


def extract_explanation_text_from(container: Locator) -> str:
    explanation = container.locator(".zb-explanation")
    if explanation.count() == 0:
        return ""
    return explanation.first.inner_text().strip()


def is_completed(page: Page) -> bool:
    """CONFIRMED: chevron aria-label flips to 'Question completed'."""
    chevron = page.locator(".zb-chevron")
    if chevron.count() == 0:
        return False
    return (chevron.first.get_attribute("aria-label") or "") == "Question completed"


def wait_for_matching_row_feedback(row: Locator, timeout_ms: int = 3000) -> None:
    """CONFIRMED markup: a dropped term gets graded per-row, with an
    <h3 class="message">Correct</h3> (or presumably Incorrect) appearing
    inside that row's .definition-match-explanation — same feedback pattern
    as MC's .zb-explanation, just scoped to one row instead of one
    question."""
    try:
        row.locator(".definition-match-explanation h3").wait_for(timeout=timeout_ms)
    except Exception:
        pass


def read_matching_row_result(row: Locator) -> str:
    """Returns 'correct' | 'incorrect' | 'unknown' for one .definition-row,
    read from its .definition-match-explanation feedback."""
    explanation = row.locator(".definition-match-explanation")
    if explanation.count() == 0:
        return "unknown"
    text = explanation.first.inner_text().strip().lower()
    if text.startswith("incorrect"):
        return "incorrect"
    if text.startswith("correct"):
        return "correct"
    return "unknown"


_COMPLETION_LABEL_RE = re.compile(r"^([\d.]+)\s+(\d+)\s+out of\s+(\d+)$")


def read_completion_summary(page: Page) -> dict:
    """CONFIRMED markup: a 'Completion details' button (aria text "Completion
    details") expands a panel of `.activity-type-info-container` blocks (one
    per activity type — e.g. "Participation activities"), each holding
    `.activity-completion` buttons whose aria-label is "<number> <earned> out
    of <possible>" (e.g. "2.1.8 1 out of 1").

    This is ZyBooks' own authoritative record of what's actually been
    earned, independent of anything this agent scraped or logged itself —
    the right thing to cross-check the agent's own `result` field against,
    and a much better way to tell "already done" from "not yet attempted"
    than inferring it from DOM shape. Returns
    {activity_number: {"earned": int, "possible": int, "type": str}}."""
    expand_button = page.get_by_role("button", name="Completion details")
    if expand_button.count() > 0:
        expand_button.first.click()
        page.wait_for_timeout(300)

    summary = {}
    sections = page.locator(".activity-type-info-container")
    for i in range(sections.count()):
        section = sections.nth(i)
        header_text = section.locator(".activity-type-header").inner_text().strip().lower()
        if "participation" in header_text:
            activity_kind = "participation"
        elif "challenge" in header_text:
            activity_kind = "challenge"
        else:
            activity_kind = "unknown"

        buttons = section.locator(".activity-completion")
        for j in range(buttons.count()):
            label = (buttons.nth(j).get_attribute("aria-label") or "").strip()
            m = _COMPLETION_LABEL_RE.match(label)
            if m:
                number, earned, possible = m.groups()
                summary[number] = {"earned": int(earned), "possible": int(possible), "type": activity_kind}

    return summary
