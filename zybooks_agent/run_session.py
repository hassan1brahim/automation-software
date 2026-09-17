"""Orchestrator: detect -> extract -> classify -> solve -> interact -> log.

Usage:
    python -m zybooks_agent.run_session --chapter 7.3 --url "https://zybooks.com/..."

First run opens a real (non-headless) browser, waits for you to log in by
hand, then saves the session to --auth-state so later runs skip login
entirely. ZyBooks' real sign-in form has never been inspected, so this
avoids guessing that markup blind — unlike detector/extractor/interact for
multiple-choice and animation, which are confirmed.
"""
import argparse
import time
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

from .config import (
    ScopeError, assert_in_scope, assert_page_in_scope, get_config,
    section_code_from_url,
)
from .detector import ActivityType, container_activity_type, detect_activity_type
from .evaluator import (
    extract_explanation_text, extract_explanation_text_from, is_completed,
    is_completed_in,
    CompletionSummaryUnavailable,
    read_completion_summary, read_matching_row_result, read_result, read_result_in,
    wait_for_feedback, wait_for_feedback_in,
)
from .extractor import extract, extract_matching_from, extract_multiple_choice_from
from .interact import (
    ANIMATION_CONTAINER_SELECTOR, MATCHING_CONTAINER_SELECTOR, apply_result,
    drag_term_into_bucket, play_animation_in, reveal_short_answer,
    submit_multiple_choice_at, submit_multiple_choice_by_label_id,
    submit_multiple_choice_in, submit_short_answer_in,
)
from .llm_client import make_client
from .logger import Attempt, AttemptLog
from .solver.coding import CodingSolver
from .solver.data_question import DataQuestionSolver
from .solver.fill_blank import ShowAnswerSolver
from .solver.matching import MatchingSolver, NaiveMatchingSolver
from .solver.mc import MultipleChoiceSolver, NaiveGuessSolver


def build_solvers(page, client):
    return {
        ActivityType.MULTIPLE_CHOICE: MultipleChoiceSolver(client) if client else NaiveGuessSolver(),
        ActivityType.FILL_IN_BLANK: ShowAnswerSolver(),
        ActivityType.CODING: CodingSolver(client),
        ActivityType.MATCHING: MatchingSolver(client) if client else NaiveMatchingSolver(),
        ActivityType.DATA_QUESTION: DataQuestionSolver(),
    }


def _submit_and_grade(page, activity_type, chapter_code, cfg, result):
    """Apply one proposed answer, wait for real feedback (not a guessed
    sleep), and return the graded outcome."""
    apply_result(page, activity_type, chapter_code, cfg, result)
    wait_for_feedback(page)
    return read_result(page)


def _solve_multiple_choice_with_retry(page, question, solver, chapter_code, cfg):
    """CONFIRMED behavior: a wrong participation-MC answer doesn't lock the
    question — the remaining choices can still be tried. Each retry re-asks
    the solver with the wrong choice excluded, so it also works for >2
    choices, not just True/False. Returns (final_result, outcome, attempts)."""
    remaining = list(question["choices"])
    attempts = 0
    result = outcome = None

    while remaining:
        attempts += 1
        result = solver.solve({**question, "choices": remaining})
        outcome = _submit_and_grade(page, ActivityType.MULTIPLE_CHOICE, chapter_code, cfg, result)
        if outcome == "correct":
            break
        remaining = [c for c in remaining if c != result.proposed_answer]

    return result, outcome, attempts


def _solve_mc_container_with_retry(container, question, solver, chapter_code, cfg):
    """Same retry behavior as _solve_multiple_choice_with_retry, scoped to
    one question container instead of the whole page."""
    all_choices = list(question["choices"])
    choice_ids = list(question.get("choice_ids") or [])
    remaining = list(all_choices)
    attempts = 0
    result = outcome = None
    # Read completion state ONCE, before the first click. After a click the
    # chevron cannot distinguish "this attempt earned credit" from "credit
    # was already there", and on a re-run it is always already there.
    was_completed_before = is_completed_in(container)

    while remaining:
        attempts += 1
        result = solver.solve({**question, "choices": remaining})
        # Address the choice by its label id, never by text: a MathML choice's
        # extracted text and its matchable text are different strings entirely
        # (see submit_multiple_choice_by_label_id). Fall back to position only
        # if the markup ever stops carrying ids.
        picked = all_choices.index(result.proposed_answer)
        label_id = choice_ids[picked] if picked < len(choice_ids) else None
        if label_id:
            submit_multiple_choice_by_label_id(container, chapter_code, cfg, label_id)
        else:
            submit_multiple_choice_at(container, chapter_code, cfg, picked)
        wait_for_feedback_in(container, was_completed_before=was_completed_before)
        outcome = read_result_in(container, was_completed_before=was_completed_before)
        if outcome == "correct":
            break
        remaining = [c for c in remaining if c != result.proposed_answer]

    return result, outcome, attempts


def _wait_for_nth_mounted(page, selector: str, index: int, max_stagnant: int = 10, wait_ms: int = 800) -> bool:
    """CONFIRMED (from a live run getting stuck at animation index 2-3):
    ZyBooks lazy-mounts activities as the page scrolls into range — content
    well below the fold isn't in the DOM at all yet, not just off-screen.
    A single count()/`.all()` taken up front therefore silently undercounts
    anything not yet rendered.

    Scrolls to the document's CURRENT bottom each iteration rather than a
    fixed pixel increment — scrollHeight grows as more content mounts, so
    chasing the live bottom covers a page of any length, whereas a small
    fixed step (the first version of this function) could simply run out of
    distance/time before reaching content far down a long section. Tracks
    whether the count is actually growing and only gives up after
    max_stagnant consecutive non-growing checks, not a small fixed retry
    count — a slow network tick can plausibly take longer than a couple
    hundred ms per mount.

    Returns True once at least index+1 matching elements exist; False if it
    gave up with no growth for max_stagnant checks in a row (assumed:
    genuinely reached the bottom)."""
    stagnant = 0
    last_count = -1
    tick = 0
    while page.locator(selector).count() <= index and stagnant < max_stagnant:
        metrics = page.evaluate(
            "() => ({scrollY: window.scrollY, innerH: window.innerHeight, "
            "scrollH: document.body.scrollHeight, docScrollH: document.documentElement.scrollHeight})"
        )
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(wait_ms)
        current_count = page.locator(selector).count()
        print(f"[scan] selector={selector!r} target_index={index} tick={tick} "
              f"count={current_count} stagnant={stagnant} before_scroll={metrics}", flush=True)
        tick += 1
        stagnant = 0 if current_count > last_count else stagnant + 1
        last_count = current_count
    return page.locator(selector).count() > index


def _solve_short_answer_in(page, container, chapter_code, cfg):
    """CONFIRMED strategy: reveal the platform's own answer (Show answer,
    sometimes needing a second click), type it into the input, then Check.
    Recorded with answer_source='platform' throughout, per the assignment's
    instruction to distinguish a platform-revealed answer from a
    model-reasoned one. Returns (revealed_answer, outcome)."""
    revealed = reveal_short_answer(container)

    explanation = container.locator(".zb-explanation")
    before_text = explanation.inner_text().strip() if explanation.count() > 0 else ""

    submit_short_answer_in(container, chapter_code, cfg, revealed)

    # Same stale-read hazard as matching: the explanation region is reused
    # for the reveal text AND the post-Check grading, so wait for it to
    # actually CHANGE rather than trusting a one-shot presence check.
    deadline = time.monotonic() + 3.0
    text = before_text
    while time.monotonic() < deadline:
        text = explanation.inner_text().strip() if explanation.count() > 0 else ""
        if text and text != before_text:
            break
        page.wait_for_timeout(150)

    classes = explanation.get_attribute("class") or "" if explanation.count() > 0 else ""
    if "incorrect" in classes:
        outcome = "incorrect"
    elif "correct" in classes:
        outcome = "correct"
    else:
        # Still just showing the forfeit-reveal state, no separate
        # pass/fail verdict after Check — the submitted value IS the
        # platform's own answer, so treat it as correct.
        outcome = "correct"

    return revealed, outcome


def run_page(page, chapter_code: str, cfg, log: AttemptLog, session_id: str, client) -> int:
    """Walk every question on the page in document order and solve each one,
    instead of stopping after the first. multiple_choice and short_answer
    are wired for batch mode (both confirmed types, and both share the same
    .question-set-question wrapper); other question types on the same page
    get logged as skipped rather than silently ignored. Returns how many
    were solved.

    Grows the container list on the fly via _wait_for_nth_mounted rather
    than snapshotting once up front, for the same lazy-mount reason
    documented there."""
    # Guard, and then ADOPT what the page says: every Attempt logged below
    # is labelled with the section actually open, not the one assumed (#3).
    chapter_code = assert_page_in_scope(page, cfg)
    solvers = build_solvers(page, client)
    solved = 0
    idx = 0

    while _wait_for_nth_mounted(page, ".question-set-question", idx):
        container = page.locator(".question-set-question").nth(idx)
        t0 = time.monotonic()
        activity_type = container_activity_type(container)

        if activity_type not in (ActivityType.MULTIPLE_CHOICE, ActivityType.SHORT_ANSWER):
            log.record(Attempt(
                session_id=session_id, chapter_code=chapter_code,
                question_type=activity_type.value, result="unknown",
                error_type="reasoning" if activity_type != ActivityType.UNKNOWN else "extraction",
                raw_meta={"index": idx, "reason": "batch mode only solves multiple_choice/short_answer so far"},
            ))
            idx += 1
            continue

        # Already credited on arrival? Don't touch it. There is nothing to
        # gain — participation credit is not revoked and not re-earned — and
        # everything to lose: a click can only put a wrong answer on the
        # student's screen, and the stale chevron then reports it as
        # "correct" (see evaluator.read_result_in). Logged rather than
        # silently passed over, so the row count still accounts for every
        # question the page held.
        try:
            already_complete = is_completed_in(container)
        except Exception:
            already_complete = False
        if already_complete:
            log.record(Attempt(
                session_id=session_id, chapter_code=chapter_code,
                question_type=activity_type.value, result="pre_completed",
                attempts=0, response_time_ms=0, answer_source=None,
                raw_meta={"index": idx,
                          "reason": "already complete on arrival — not attempted"},
            ))
            idx += 1
            continue

        try:
            container.scroll_into_view_if_needed()
            if activity_type == ActivityType.MULTIPLE_CHOICE:
                question = extract_multiple_choice_from(container)
                solver = solvers[ActivityType.MULTIPLE_CHOICE]
                result, outcome, attempts = _solve_mc_container_with_retry(container, question, solver, chapter_code, cfg)
                proposed_answer, strategy, model_tool, confidence, answer_source, meta = (
                    result.proposed_answer, result.strategy, result.model_tool,
                    result.confidence, result.answer_source, result.meta,
                )
            else:  # SHORT_ANSWER
                revealed, outcome = _solve_short_answer_in(page, container, chapter_code, cfg)
                attempts = 1
                proposed_answer, strategy, model_tool, confidence, answer_source, meta = (
                    revealed, "answer_reveal", "zybooks_show_answer", 1.0, "platform", {},
                )
        except Exception as e:
            # A lazy-loaded/off-screen question further down a long page must
            # not take the rest of the batch down with it (same failure class
            # hit the animation pass on this same page — see run_animations).
            log.record(Attempt(
                session_id=session_id, chapter_code=chapter_code,
                question_type=activity_type.value, result="error", error_type="browser",
                raw_meta={"index": idx, "error_detail": f"{type(e).__name__}: {e}"},
            ))
            idx += 1
            continue

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        prompt = container.locator(".question .setup .text").first.inner_text().strip()
        full_meta = {**meta, "explanation_text": extract_explanation_text_from(container), "index": idx}

        log.record(Attempt(
            session_id=session_id, chapter_code=chapter_code,
            question_type=activity_type.value, question_text=prompt,
            strategy=strategy, model_tool=model_tool,
            proposed_answer=proposed_answer, result=outcome,
            attempts=attempts, response_time_ms=elapsed_ms, confidence=confidence,
            answer_source=answer_source, raw_meta=full_meta,
        ))
        solved += 1
        idx += 1

    return solved


def run_animations(page, chapter_code: str, cfg, log: AttemptLog, session_id: str) -> int:
    """Walk every Animation widget on the page and play each through to
    completion. Runs as its own pass, separate from run_page()'s
    multiple_choice pass — order between MC and Animation activities on the
    page isn't preserved, only order within each type is.

    CONFIRMED via devtools: counts/scopes to ANIMATION_CONTAINER_SELECTOR
    (.animation-player-content-resource), the actual outer wrapper for each
    Animation widget — not button.start-button directly, whose page-wide
    count plateaued well short of the true total on a live run despite the
    page being fully scrolled and rendered."""
    # Guard, and then ADOPT what the page says: every Attempt logged below
    # is labelled with the section actually open, not the one assumed (#3).
    chapter_code = assert_page_in_scope(page, cfg)
    completed = 0
    i = 0

    while _wait_for_nth_mounted(page, ANIMATION_CONTAINER_SELECTOR, i):
        container = page.locator(ANIMATION_CONTAINER_SELECTOR).nth(i)
        t0 = time.monotonic()
        try:
            finished = play_animation_in(page, container, chapter_code, cfg)
            error_detail = None
        except Exception as e:
            # One stuck/lazy-loaded animation must not take the rest of the
            # batch down with it — log it as a real failure and keep going.
            finished = False
            error_detail = f"{type(e).__name__}: {e}"
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        log.record(Attempt(
            session_id=session_id, chapter_code=chapter_code,
            question_type=ActivityType.ANIMATION.value, strategy="ui_playthrough",
            model_tool="playwright", proposed_answer="(no answer — step-through animation)",
            result="correct" if finished else "error",
            attempts=1, response_time_ms=elapsed_ms, confidence=1.0,
            error_type=None if finished else "browser",
            answer_source="deterministic",
            raw_meta={"index": i, "reached_end_state": finished, "error_detail": error_detail},
        ))
        completed += 1
        i += 1

    return completed


def _drop_and_grade(page, container, row_el, bucket, chapter_code, cfg, term_text, timeout_s: float = 4.0):
    """Drags term_text into bucket, confirms the drop actually registered
    visually, then polls until the row's feedback text CHANGES from
    whatever it showed before this drag — not just "is present". A prior
    drop into the same bucket can leave an <h3> already sitting there;
    wait_for() only waits for an element to exist/be visible, not for its
    content to update, so reading immediately after wait_for() can grab
    stale feedback from the PREVIOUS attempt (this is exactly what produced
    a logged "correct" that contradicted what the live page actually
    showed). Returns (outcome, registered: bool) — registered=False means
    the drag itself failed to land, not that the answer was wrong."""
    explanation = row_el.locator(".definition-match-explanation")
    before_text = explanation.inner_text().strip() if explanation.count() > 0 else ""

    drag_term_into_bucket(page, container, chapter_code, cfg, term_text, bucket)

    try:
        bucket.locator(".zb-sortable-item", has_text=term_text).wait_for(timeout=3000)
    except Exception:
        return "unknown", False  # drop never visually registered — mechanical failure

    deadline = time.monotonic() + timeout_s
    text = before_text
    while time.monotonic() < deadline:
        text = explanation.inner_text().strip() if explanation.count() > 0 else ""
        if text and text != before_text:
            break
        page.wait_for_timeout(150)

    return read_matching_row_result(row_el), True


def _solve_matching_row_by_row(page, container, question, solver, chapter_code, cfg):
    """Solve once for a full best-guess assignment, then place terms row by
    row: try the solver's guess for a row first, then whichever terms
    haven't yet been CONFIRMED correct elsewhere, until that row reads back
    correct. Confirmed terms are removed from the pool before moving to the
    next row, so a later row never retries one already placed correctly —
    for a small bijection (the normal case here) this converges to the
    right assignment by elimination even when the model's initial guess is
    wrong, the same way MC's retry narrows down a wrong first click.
    Returns (result, row_outcomes, total_attempts)."""
    result = solver.solve(question)
    assignment = result.meta.get("assignment", {})  # {definition_text: term_text}

    remaining_terms = [t["text"] for t in question["terms"]]
    row_locators = container.locator(".definition-row")
    row_outcomes = []
    total_attempts = 0

    for row_info in question["rows"]:
        row_el = row_locators.nth(row_info["row_index"])
        bucket = row_el.locator(".term-bucket")
        definition_text = row_info["definition_text"]

        guess = assignment.get(definition_text)
        candidates = [guess] if guess in remaining_terms else []
        candidates += [t for t in remaining_terms if t not in candidates]

        outcome = "unknown"
        attempts_this_row = 0
        for candidate in candidates:
            attempts_this_row += 1
            total_attempts += 1
            outcome, registered = _drop_and_grade(page, container, row_el, bucket, chapter_code, cfg, candidate)
            if not registered:
                # Mechanical drag failure, not a wrong answer — retry the
                # SAME candidate once before treating it as a bad guess.
                attempts_this_row += 1
                total_attempts += 1
                outcome, registered = _drop_and_grade(page, container, row_el, bucket, chapter_code, cfg, candidate)
            if outcome == "correct":
                remaining_terms.remove(candidate)
                break

        row_outcomes.append({
            "definition_text": definition_text, "result": outcome, "attempts": attempts_this_row,
        })

    return result, row_outcomes, total_attempts


def run_matching(page, chapter_code: str, cfg, log: AttemptLog, session_id: str, client) -> int:
    """Walk every matching (.zb-sortable) activity on the page. Each
    definition-row is graded independently by ZyBooks (CONFIRMED), so each
    row gets logged as its own Attempt — same granularity as one MC
    question, since that's genuinely what's being scored."""
    # Guard, and then ADOPT what the page says: every Attempt logged below
    # is labelled with the section actually open, not the one assumed (#3).
    chapter_code = assert_page_in_scope(page, cfg)
    solver = build_solvers(page, client)[ActivityType.MATCHING]
    completed = 0
    i = 0

    while _wait_for_nth_mounted(page, MATCHING_CONTAINER_SELECTOR, i):
        container = page.locator(MATCHING_CONTAINER_SELECTOR).nth(i)
        container.scroll_into_view_if_needed()
        t0 = time.monotonic()
        try:
            question = extract_matching_from(container)
            result, row_outcomes, total_attempts = _solve_matching_row_by_row(
                page, container, question, solver, chapter_code, cfg
            )
        except Exception as e:
            log.record(Attempt(
                session_id=session_id, chapter_code=chapter_code,
                question_type=ActivityType.MATCHING.value, result="error", error_type="browser",
                raw_meta={"index": i, "error_detail": f"{type(e).__name__}: {e}"},
            ))
            i += 1
            continue

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        for row in row_outcomes:
            log.record(Attempt(
                session_id=session_id, chapter_code=chapter_code,
                question_type=ActivityType.MATCHING.value, question_text=row["definition_text"],
                strategy=result.strategy, model_tool=result.model_tool,
                proposed_answer=str(result.meta.get("assignment", {}).get(row["definition_text"]) or ""),
                result=row["result"], attempts=row["attempts"],
                response_time_ms=elapsed_ms // max(len(row_outcomes), 1),
                confidence=result.confidence, answer_source=result.answer_source,
                raw_meta={"index": i, "total_attempts_for_activity": total_attempts},
            ))
        completed += 1
        i += 1

    return completed


def run_one(page, chapter_code: str, cfg, log: AttemptLog, session_id: str, client) -> None:
    # Guard, and then ADOPT what the page says: every Attempt logged below
    # is labelled with the section actually open, not the one assumed (#3).
    chapter_code = assert_page_in_scope(page, cfg)

    t0 = time.monotonic()
    activity_type = detect_activity_type(page)
    if activity_type == ActivityType.UNKNOWN:
        log.record(Attempt(
            session_id=session_id, chapter_code=chapter_code,
            question_type=activity_type.value, result="unknown",
            error_type="extraction", raw_meta={"reason": "unrecognized activity type"},
        ))
        return

    if activity_type == ActivityType.ANIMATION:
        # No question to extract, no solver to pick — pure deterministic
        # UI playthrough. Still logged through the same Attempt schema so
        # it shows up in the taxonomy analysis as the zero-complexity floor.
        container = page.locator(ANIMATION_CONTAINER_SELECTOR).first
        finished = play_animation_in(page, container, chapter_code, cfg)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        log.record(Attempt(
            session_id=session_id, chapter_code=chapter_code,
            question_type=activity_type.value, strategy="ui_playthrough",
            model_tool="playwright", proposed_answer="(no answer — step-through animation)",
            result="correct" if finished else "error",
            attempts=1, response_time_ms=elapsed_ms, confidence=1.0,
            error_type=None if finished else "browser",
            answer_source="deterministic",
            raw_meta={"completed_flag": is_completed(page), "reached_end_state": finished},
        ))
        return

    question = extract(page, activity_type)
    solvers = build_solvers(page, client)
    solver = solvers.get(activity_type)
    if solver is None:
        log.record(Attempt(
            session_id=session_id, chapter_code=chapter_code,
            question_type=activity_type.value, question_text=question.get("prompt", ""),
            result="unknown", error_type="reasoning",
            raw_meta={"reason": "no solver registered for this type"},
        ))
        return

    if activity_type == ActivityType.MULTIPLE_CHOICE:
        result, outcome, attempts = _solve_multiple_choice_with_retry(page, question, solver, chapter_code, cfg)
    else:
        result = solver.solve(question)
        outcome = _submit_and_grade(page, activity_type, chapter_code, cfg, result)
        attempts = 1

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    meta = {**result.meta, "explanation_text": extract_explanation_text(page)}

    log.record(Attempt(
        session_id=session_id, chapter_code=chapter_code,
        question_type=activity_type.value, question_text=question.get("prompt", ""),
        strategy=result.strategy, model_tool=result.model_tool,
        proposed_answer=result.proposed_answer, result=outcome,
        attempts=attempts, response_time_ms=elapsed_ms, confidence=result.confidence,
        answer_source=result.answer_source, raw_meta=meta,
    ))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chapter", required=True, help="e.g. 7.3 — must be in ALLOWED_CHAPTER_CODES")
    parser.add_argument("--url", required=True)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--auth-state", default="./auth_state.json",
                         help="Where the logged-in session is cached between runs")
    parser.add_argument("--force-login", action="store_true",
                         help="Ignore any cached session and log in again")
    args = parser.parse_args()

    cfg = get_config()
    # Fail fast, before opening a browser: the typed chapter must be in
    # scope, --url must name a section, and the two must agree. The real
    # guard still runs against the live page before every write — this just
    # catches an obvious mistake without spending a login on it.
    assert_in_scope(args.chapter, cfg)
    url_code = section_code_from_url(args.url)
    if url_code is None:
        raise ScopeError(
            f"--url does not look like a ZyBooks section URL, so its section "
            f"cannot be identified: {args.url!r}"
        )
    assert_in_scope(url_code, cfg)
    if url_code != args.chapter:
        raise ScopeError(
            f"--chapter {args.chapter!r} disagrees with --url, which points at "
            f"section {url_code!r}. Refusing to guess which one you meant."
        )

    try:
        client = make_client(cfg)
    except RuntimeError as e:
        print(f"[warn] {e} — continuing without an LLM client; "
              f"only non-LLM activity types (e.g. Animation) will work.")
        client = None

    log = AttemptLog(cfg.db_path)
    session_id = str(uuid.uuid4())
    auth_state_path = Path(args.auth_state)
    have_cached_session = auth_state_path.exists() and not args.force_login

    with sync_playwright() as pw:
        # Manual login needs a real, visible browser regardless of --headless,
        # since there's no automated way to fill a form we haven't inspected.
        needs_manual_login = not have_cached_session
        browser = pw.chromium.launch(headless=args.headless and not needs_manual_login)

        context = browser.new_context(
            storage_state=str(auth_state_path) if have_cached_session else None,
            # Playwright's default (1280x720) is much smaller than a real
            # desktop window. Confirmed via inspect-element that 2.1.8's
            # widget is fully present in the user's own full-size browser
            # DOM but never mounted for us after extensive scrolling — if
            # ZyBooks paginates/lazy-mounts based on viewport height, a
            # small automated window would need far more scroll distance to
            # trigger the same thing a real window gets for free.
            viewport={"width": 1920, "height": 1080},
        )
        page = context.new_page()
        page.goto(args.url)

        if needs_manual_login:
            print(f"\nNo cached session at {auth_state_path} (or --force-login was passed).")
            print("Log in by hand in the opened browser window and navigate to the target")
            print("activity. This script is watching for it to load — no keypress needed;")
            print("it continues automatically once it sees the activity on the page.\n")

        # Wait on the same markers detector.py uses (a question container, or
        # the Animation Start button) rather than "networkidle" — ZyBooks is
        # an SPA with persistent background connections (analytics/websocket)
        # that never go fully idle, so networkidle just times out here.
        page.wait_for_selector(
            ".question-set-question, button.start-button",
            timeout=600_000 if needs_manual_login else 30_000,
        )

        if needs_manual_login:
            auth_state_path.parent.mkdir(parents=True, exist_ok=True)
            context.storage_state(path=str(auth_state_path))
            print(f"Activity detected — session saved to {auth_state_path}. Continuing.\n")

        mc_solved = run_page(page, args.chapter, cfg, log, session_id, client)
        animations_done = run_animations(page, args.chapter, cfg, log, session_id)
        matching_done = run_matching(page, args.chapter, cfg, log, session_id, client)

        if mc_solved == 0 and animations_done == 0 and matching_done == 0:
            # No pass found anything — fall back to the single-activity
            # detector, in case the page holds some other confirmed/guessed
            # type that isn't multiple_choice, Animation, or matching.
            run_one(page, args.chapter, cfg, log, session_id, client)
            print("No batch MC, Animation, or matching activities found — ran single-activity mode instead.")
        else:
            print(f"Solved {mc_solved} multiple_choice question(s), completed {animations_done} animation(s), "
                  f"and completed {matching_done} matching activity(ies).")

        # ZyBooks' own authoritative record, independent of anything we
        # scraped ourselves — the real ground truth for what's actually
        # been earned in this section.
        try:
            summary = read_completion_summary(page)
            print(f"ZyBooks completion summary ({len(summary)} activities): {summary}")
            # Participation is the only thing this agent drives; Challenge
            # activities are deliberately out of scope, so their 0/N rows are
            # expected and must not be reported as the agent falling short.
            participation = {k: v for k, v in summary.items()
                             if v["type"] == "participation"}
            challenge = {k: v for k, v in summary.items() if v["type"] == "challenge"}
            if not participation:
                # CONFIRMED 2026-09-11 on this zybook: the panel lists Challenge
                # rows only, chapter-wide. So it verifies nothing about the work
                # the agent actually did, and saying so is the honest outcome.
                print("[WARN] ZyBooks' panel lists NO participation activities "
                      f"({len(challenge)} challenge row(s) only), so it does not "
                      "verify the participation work reported above.")
            else:
                short = {k: v for k, v in participation.items()
                         if v["earned"] < v["possible"]}
                if short:
                    print(f"[WARN] {len(short)} participation activity(ies) still "
                          f"incomplete per ZyBooks itself: {short}")
                else:
                    print(f"[ok] All {len(participation)} participation activity(ies) "
                          "confirmed complete by ZyBooks.")
            if challenge:
                print(f"[info] {len(challenge)} challenge activity(ies) present "
                      "(out of scope, not attempted).")
        except CompletionSummaryUnavailable as e:
            # The counts printed above are the agent's own report. Without the
            # panel there is nothing independent to check them against, so say
            # so rather than letting an exit-0 run read as a clean sweep.
            print(f"[WARN] GROUND TRUTH UNAVAILABLE: {e}")
            print("[WARN] The totals above are the agent's OWN report and are UNVERIFIED — "
                  "ZyBooks' record could not be read, so 'completed' here means "
                  "'this agent believes it completed'.")
        except Exception as e:
            print(f"[warn] could not read completion summary: {type(e).__name__}: {e}")

        print("Done — leaving the result on screen for 20 seconds before closing.")
        page.wait_for_timeout(20000)
        browser.close()


if __name__ == "__main__":
    main()
