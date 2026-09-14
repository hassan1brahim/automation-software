"""Browser Interaction — the only module allowed to write to the page.

Every entry point resolves the section the BROWSER IS ACTUALLY ON (from
page.url) and checks that against Config.allowed_chapter_codes before
touching anything. This is the one non-negotiable safety property of the
whole project: no write action reaches a chapter outside the approved
sandbox, ever, regardless of what a solver or the orchestrator computed.

The chapter_code parameters are retained for logging and error messages only.
They are what the CALLER believed; they no longer gate anything, because a
caller's belief is exactly what fails when the page moves on its own.
"""
import re
import time

from playwright.sync_api import Locator, Page

from .config import Config, assert_page_in_scope
from .detector import ActivityType
from .solver.base import SolveResult



def choice_matcher(choice_text: str) -> "re.Pattern[str] | None":
    r"""Build a whitespace-tolerant matcher for one answer choice.

    CONFIRMED 2026-09-11 on 3.3: ZyBooks renders inline maths as MathML, so
    each token becomes its own block element and `inner_text()` comes back
    with newlines baked in — "𝐴\nand\n𝐵", "𝑃\n⁡\n(\n𝐴\nand\n𝐵\n)". Feeding
    that straight back as a `has_text=` STRING never matches, because
    Playwright normalises the element's text before comparing but takes the
    supplied string literally. Every such question failed on a 30s click
    timeout: five in one run, all of them maths-bearing, none of them a
    reasoning failure.

    A regex is matched against the raw text content, so joining the tokens
    with `\s*` matches whether ZyBooks renders them inline or one per line.
    Returns None for empty text, where the caller must not filter at all
    rather than match everything.
    """
    tokens = [re.escape(t) for t in (choice_text or "").split()]
    if not tokens:
        return None
    return re.compile(r"\s*".join(tokens))

def submit_multiple_choice(page: Page, chapter_code: str, cfg: Config, choice_text: str) -> None:
    """CONFIRMED: no separate Submit button on participation MC — clicking the
    row itself (.zb-radio-button, which wraps the input + label) triggers
    grading. If a Challenge-mode MC turns out to need an explicit submit,
    branch on detect_grading_mode() before calling this."""
    assert_page_in_scope(page, cfg)
    matcher = choice_matcher(choice_text)
    if matcher is None:
        raise ValueError("refusing to click a choice from empty choice_text")
    page.locator(".zb-radio-button", has_text=matcher).first.click()


def submit_multiple_choice_in(container: Locator, chapter_code: str, cfg: Config, choice_text: str) -> None:
    """Container-scoped twin of submit_multiple_choice, for a page with more
    than one question — clicks the matching choice row within THIS question
    only, so it can't accidentally click a choice in a different question
    that happens to share the same text (e.g. two True/False questions)."""
    assert_page_in_scope(container, cfg)
    matcher = choice_matcher(choice_text)
    if matcher is None:
        # has_text=None is "no filter", which would match every row and click
        # whichever came first — submitting an answer nobody chose. Fail loudly
        # instead: an empty choice means extraction broke upstream.
        raise ValueError("refusing to click a choice from empty choice_text")
    container.locator(".zb-radio-button", has_text=matcher).first.click()


def submit_multiple_choice_by_label_id(container: Locator, chapter_code: str,
                                       cfg: Config, label_id: str) -> None:
    """Click a choice by its label id — an exact selector, not a text match.

    CONFIRMED 2026-09-11 markup: every choice is
        <input type="radio" aria-labelledby="<uuid>">
        <label id="<uuid>">...</label>
    so `input[aria-labelledby="<uuid>"]` addresses one specific choice.

    Preferred over positional clicking because ZyBooks lazy-mounts and
    re-renders: an index captured at extraction can refer to a different row
    by the time the click happens, and that failure is silent. The id moves
    with the choice.

    Text matching is not an option here at all. The same MathML row reports
    innerText '\U0001d434\nand\U0001d435' (math italic, newline separated) and
    textContent 'AandB' (ASCII, no separators); extraction reads the former
    and Playwright matches the latter, so the codepoints AND the separators
    differ. Five questions in one run were lost to 30s timeouts this way.
    """
    assert_page_in_scope(container, cfg)
    if not label_id:
        raise ValueError("refusing to click a choice without a label id")
    # Click the row: the input itself is visually replaced by a styled span,
    # and clicking the row is the confirmed grading trigger.
    row = container.locator(f'.zb-radio-button:has(input[aria-labelledby="{label_id}"])')
    if row.count() == 0:
        raise LookupError(f"no choice row for label id {label_id}")
    row.first.click()


def submit_multiple_choice_at(container: Locator, chapter_code: str, cfg: Config, index: int) -> None:
    """Click the choice at `index` within THIS question. Index, not text.

    CONFIRMED 2026-09-11 on 3.3: text matching cannot work for a MathML
    choice. The same row reports two different strings:

        innerText   = '\U0001d434\nand\n\U0001d435'   (math italic, newline separated)
        textContent = 'AandB'                             (ASCII, no separators)

    Extraction reads innerText; Playwright's has_text matches the text
    content. So the codepoints differ (U+1D434 vs U+0041) AND the separators
    differ, and no matcher over the extracted string can bridge that. A
    whitespace-tolerant regex was tried first and still missed, because
    whitespace was never the whole problem.

    The index is unambiguous: extraction and clicking both walk
    `.zb-radio-button` in DOM order within the same container, so position N
    is the same choice on both sides regardless of how it renders.
    """
    assert_page_in_scope(container, cfg)
    rows = container.locator(".zb-radio-button")
    if index < 0 or index >= rows.count():
        raise IndexError(
            f"choice index {index} out of range for {rows.count()} choice(s)"
        )
    rows.nth(index).click()

def fill_blank_inputs(page: Page, chapter_code: str, cfg: Config, value: str) -> None:
    assert_page_in_scope(page, cfg)
    page.locator("input.zb-blank").first.fill(value)
    page.get_by_role("button", name="Submit").click()


def reveal_short_answer(container: Locator) -> str:
    """CONFIRMED: .show-answer-button reveals the correct answer text in
    .forfeit-answer. Observed needing a second click on some instances
    (likely a confirm step) rather than revealing on the first click every
    time — retry once before giving up."""
    show_button = container.get_by_role("button", name="Show answer")
    show_button.click()
    # CONFIRMED 2026-09-11 on 3.3: a question with several accepted answers
    # renders ONE .forfeit-answer span per alternative ("0.495 or 0.498 or
    # .495 or 0.5" is four spans), so an unqualified locator is a strict-mode
    # violation and wait_for() raises before anything is typed. Any one of
    # them is accepted, so take the first.
    answer_el = container.locator(".forfeit-answer").first
    try:
        answer_el.wait_for(state="visible", timeout=3000)
    except Exception:
        show_button.click()
        answer_el.wait_for(state="visible", timeout=5000)
    return answer_el.first.inner_text().strip()


def submit_short_answer_in(container: Locator, chapter_code: str, cfg: Config, value: str) -> None:
    """CONFIRMED markup: input.zb-input is the answer field, .check-button
    submits it (aria/text "Check")."""
    assert_page_in_scope(container, cfg)
    container.locator("input.zb-input").first.fill(value)
    container.get_by_role("button", name="Check").click()


# CONFIRMED 2026-09-10 via live DOM dump (3.1.1 and 3.1.3): the bare
# ".animation-player-content-resource" class is worn by BOTH the outer
# activity card ("... interactive-activity-container large participation")
# AND its own nested player widget ("content-resource ... overflow-auto"),
# both sharing the same content_resource_id. nth()-indexing over that
# selector interleaves the two, so every animation was being processed
# twice: once via the outer card (succeeds), once via the now-already-
# completed inner widget (its start-button is gone, so this 15s-timeouts).
# ".content-resource.animation-player-content-resource" matches only the
# real inner widget, one per activity.
ANIMATION_CONTAINER_SELECTOR = ".content-resource.animation-player-content-resource"


def play_animation_in(page: Page, container: Locator, chapter_code: str, cfg: Config,
                       use_2x_speed: bool = True, timeout_s: float = 60.0) -> bool:
    """CONFIRMED control flow for a zyBooks Animation participation activity
    (e.g. "2.1.4: A first program in Python" — a step-through demo, no
    answer to compute):

        1. check input.zb-checkbox-input  (2x speed)
        2. click button[aria-label="Start"]
        3. the Play control (button[aria-label="Play"]) cycles through three
           icon states on its inner div:
             - "play-button"               idle, click it to advance
             - "play-button bounce"        idle (bounce is just an attention cue)
             - "pause-button"              currently auto-playing — don't click,
                                            just wait for it to finish the step
             - "play-button rotate-180"    finished — stop

    CONFIRMED via devtools: each Animation activity is wrapped in its own
    `.animation-player-content-resource` container (a DIFFERENT outer
    wrapper than MC's `.question-set-question`), so `container` scopes every
    lookup to one specific instance rather than indexing into a page-wide
    button.start-button locator. That page-wide count plateaued at 2 despite
    the page being fully scrolled and rendered — this container's inner
    widget content most likely populates slightly after its outer shell
    mounts, and scoping + waiting per-container sidesteps that regardless of
    the exact cause.

    Returns True if it reached the finished state before timeout_s, False
    otherwise (logged as an incomplete run, not a crash).
    """
    assert_page_in_scope(page, cfg)

    container.scroll_into_view_if_needed()

    start_button = container.locator("button.start-button")
    start_button.wait_for(state="visible", timeout=15_000)

    checkbox = container.locator("input.zb-checkbox-input")
    if use_2x_speed and checkbox.count() > 0:
        checkbox.first.check()

    start_button.click()

    play_button = container.get_by_role("button", name="Play")
    play_button.wait_for(state="visible", timeout=15_000)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        icon = play_button.locator("div").first
        classes = icon.get_attribute("class") or ""
        if "rotate-180" in classes:
            return True
        if "pause-button" in classes:
            page.wait_for_timeout(300)  # auto-playing; poll rather than click
            continue
        play_button.click()
        page.wait_for_timeout(200)

    return False


MATCHING_CONTAINER_SELECTOR = ".zb-sortable"


def drag_term_into_bucket(page: Page, container: Locator, chapter_code: str, cfg: Config,
                           term_text: str, bucket: Locator) -> None:
    """CONFIRMED markup: .zb-sortable-item.definition-match-term are the
    draggable terms; .zb-sortable-container.term-bucket (the class also
    includes "zb-sortable-container-replace", implying a new drop replaces
    whatever was already there — convenient for retries, no need to remove
    a wrong term first) are the per-row drop targets.

    Uses manual mouse choreography rather than Locator.drag_to() — ZyBooks'
    sortable widget is Ember-based and almost certainly pointer/mouse-event
    driven rather than native HTML5 drag-and-drop, which drag_to()'s
    dragstart/drop event simulation doesn't reliably trigger. A real
    mousedown -> incremental mousemove -> mouseup sequence is what a
    pointer-based drag library actually listens for.
    """
    assert_page_in_scope(page, cfg)

    term = container.locator(".zb-sortable-item.definition-match-term", has_text=term_text).first
    term.scroll_into_view_if_needed()
    bucket.scroll_into_view_if_needed()

    term_box = term.bounding_box()
    bucket_box = bucket.bounding_box()
    if not term_box or not bucket_box:
        raise RuntimeError(f"Could not get a bounding box for term {term_text!r} or its target bucket")

    start_x = term_box["x"] + term_box["width"] / 2
    start_y = term_box["y"] + term_box["height"] / 2
    end_x = bucket_box["x"] + bucket_box["width"] / 2
    end_y = bucket_box["y"] + bucket_box["height"] / 2

    page.mouse.move(start_x, start_y)
    page.mouse.down()
    # Several intermediate steps so the drag library's pointermove/dragover
    # handlers actually register the hover state, not just a single jump —
    # most drag libraries need this to recognize a valid drop target.
    steps = 8
    for i in range(1, steps + 1):
        page.mouse.move(
            start_x + (end_x - start_x) * i / steps,
            start_y + (end_y - start_y) * i / steps,
        )
        page.wait_for_timeout(30)
    page.wait_for_timeout(100)
    page.mouse.up()


def submit_code(page: Page, chapter_code: str, cfg: Config, code: str) -> None:
    assert_page_in_scope(page, cfg)
    editor = page.locator(".CodeMirror, .monaco-editor").first
    editor.click()
    page.keyboard.press("Control+A")
    page.keyboard.type(code)
    page.get_by_role("button", name="Run").click()


_DISPATCH = {
    ActivityType.MULTIPLE_CHOICE: lambda page, code, cfg, r: submit_multiple_choice(page, code, cfg, r.proposed_answer),
    ActivityType.FILL_IN_BLANK: lambda page, code, cfg, r: fill_blank_inputs(page, code, cfg, r.proposed_answer),
    ActivityType.CODING: lambda page, code, cfg, r: submit_code(page, code, cfg, r.proposed_answer),
}


def apply_result(page: Page, activity_type: ActivityType, chapter_code: str, cfg: Config, result: SolveResult) -> None:
    # Every handler below re-checks the page itself, so this is belt and
    # braces — but it keeps one rule with no exceptions: anything in this
    # module that takes `cfg` verifies where it is before it does anything.
    assert_page_in_scope(page, cfg)
    handler = _DISPATCH.get(activity_type)
    if handler is None:
        raise NotImplementedError(f"No interaction handler for {activity_type}")
    handler(page, chapter_code, cfg, result)
