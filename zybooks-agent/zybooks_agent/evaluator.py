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


def read_result_in(container: Locator, was_completed_before: bool = False) -> str:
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
    #
    # ⚠️ ONLY when the question was NOT already complete on arrival.
    # CONFIRMED 2026-09-17 (3.2, re-run of an already-credited section): the
    # chevron records that credit was earned AT SOME POINT, not that THIS
    # attempt earned it. On a re-run every chevron is already set from the
    # previous session, so this fallback reported "correct" for 16 answers
    # the user watched ZyBooks mark Incorrect on screen — and the retry loop
    # broke on that "correct" without ever trying another choice.
    # Pre-existing credit is not evidence about the attempt just made.
    if not was_completed_before and is_completed_in(container):
        return "correct"
    return "unknown"


def wait_for_feedback_in(container: Locator, timeout_ms: int = 3000,
                          was_completed_before: bool = False) -> None:
    """Races the explanation panel against the container-scoped completion
    chevron — see read_result_in's is_completed_in fallback for why a
    question can finish grading with no explanation text at all.

    ⚠️ The chevron is only a valid half of that race when the question was
    NOT already complete on arrival. An already-set chevron is in the DOM
    before the click, so .first.wait_for() returns INSTANTLY and the caller
    reads .zb-explanation before ZyBooks has rendered this attempt's
    verdict — the 2026-09-17 re-run averaged 326ms per question against
    ~900ms on fresh sections, i.e. it never waited for grading at all.
    When the question arrived complete, wait on the explanation only."""
    selector = ".zb-explanation.has-explanation"
    if not was_completed_before:
        selector += ", .question-chevron.zb-chevron[aria-label='Question completed']"
    try:
        container.locator(selector).first.wait_for(timeout=timeout_ms)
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


class CompletionSummaryUnavailable(RuntimeError):
    """ZyBooks' completion panel could not be read.

    Distinct from "read it, and nothing has been earned". Raised so that a
    BROKEN read cannot be mistaken for a real zero, which is the same
    mistake as treating an empty .zb-explanation as absence of credit.
    """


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
    {activity_number: {"earned": int, "possible": int, "type": str}}.

    Raises CompletionSummaryUnavailable when the markup this depends on is
    missing or has changed shape. It used to return {} in that case, which
    made a broken read look exactly like a section where nothing had been
    earned: on 3.2 and 3.3 (2026-09-11) the panel was simply not on the page
    and the run printed "0 activities" and exited 0, while seven activities
    sat incomplete. The agent's own counts were then the only signal, and an
    agent grading its own homework is precisely what this function exists to
    prevent. Fail loudly instead — the caller cannot verify anything without
    it, and silence let that pass unnoticed for two whole sections.
    """
    # The cookie-consent overlay sits above the expand control and swallows
    # the click, which costs a 30s timeout and then reads as "no panel".
    # Confirmed 2026-09-11: a fresh context on 3.3 failed exactly this way.
    page.evaluate(
        "() => document.querySelectorAll('.osano-cm-window, .osano-cm-dialog')"
        "        .forEach((el) => el.remove())"
    )

    # Only click when present: the panel may already be expanded, in which
    # case an absent button is not itself evidence of anything.
    expand_button = page.get_by_role("button", name="Completion details")
    if expand_button.count() > 0:
        expand_button.first.click()
        # Wait for the panel to actually render rather than guessing. The old
        # fixed 300ms was sometimes shorter than the expand animation, which
        # produced an empty read on a page whose panel was perfectly fine.
        try:
            page.locator(".activity-type-info-container").first.wait_for(timeout=5_000)
        except Exception:
            pass

    sections = page.locator(".activity-type-info-container")
    if sections.count() == 0:
        raise CompletionSummaryUnavailable(
            "no .activity-type-info-container on the page"
            + ("" if expand_button.count() > 0
               else " (and no 'Completion details' button to expand one)")
            + " — the confirmed completion markup is absent or has been renamed"
        )

    summary = {}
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

    if not summary:
        # The panel exists but nothing inside it parsed. A real section always
        # lists its activities, so this is a changed aria-label format, not a
        # section with no activities in it.
        raise CompletionSummaryUnavailable(
            f"{sections.count()} completion container(s) found but no "
            f"'<number> <earned> out of <possible>' labels parsed — the "
            f"aria-label format has changed"
        )
    return summary
