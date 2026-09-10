"""Page Detection — classify the currently displayed activity type.

CONFIRMED against real markup: ZyBooks encodes the type directly on the
question container, e.g.

    <div class="question-set-question multiple-choice-question ">

So detection reads the second class off `.question-set-question` rather than
guessing per-type inner selectors — far more robust than a fixed-position
guess, and it generalizes to any activity type once the slug is confirmed.

Only "multiple-choice" is confirmed so far (from real markup). The rest are
best-guess slugs pending one more real example each — send an inspect-element
dump of a fill-in-blank/coding/matching/data question and I'll confirm or fix
the mapping.
"""
from enum import Enum

from playwright.sync_api import Locator, Page


class ActivityType(str, Enum):
    MULTIPLE_CHOICE = "multiple_choice"
    FILL_IN_BLANK = "fill_in_blank"
    SHORT_ANSWER = "short_answer"
    MATCHING = "matching"
    CODING = "coding"
    DATA_QUESTION = "data_question"
    ANIMATION = "animation"   # not in the assignment's list, but a real zyBooks
                               # type: pure step-through UI, no answer to compute
    UNKNOWN = "unknown"


# slug (from "<slug>-question" class) -> ActivityType
_SLUG_TO_TYPE: dict[str, ActivityType] = {
    "multiple-choice": ActivityType.MULTIPLE_CHOICE,   # CONFIRMED
    "fill-in-the-blank": ActivityType.FILL_IN_BLANK,   # best guess, unconfirmed
    "short-answer": ActivityType.SHORT_ANSWER,         # CONFIRMED
    "matching": ActivityType.MATCHING,                 # best guess, unconfirmed
    "coding": ActivityType.CODING,                     # best guess, unconfirmed
    "parsons": ActivityType.CODING,                    # zyBooks "drag code blocks" variant, best guess
    "table": ActivityType.DATA_QUESTION,               # best guess, unconfirmed
    "animation": ActivityType.ANIMATION,               # best guess for the container slug
}

# zyBooks also distinguishes Participation vs Challenge activities via the
# chevron's class list (seen: "check participation"). Challenge activities
# likely need an explicit submit + have limited attempts; participation
# looks like it auto-grades on interaction. Worth recording per attempt.
def detect_grading_mode(page: Page) -> str:
    chevron = page.locator(".zb-chevron")
    if chevron.count() == 0:
        return "unknown"
    classes = chevron.first.get_attribute("class") or ""
    if "participation" in classes:
        return "participation"
    if "challenge" in classes:
        return "challenge"
    return "unknown"


def _activity_slug(page: Page) -> str | None:
    container = page.locator(".question-set-question").first
    if container.count() == 0:
        return None
    classes = (container.get_attribute("class") or "").split()
    for c in classes:
        if c.endswith("-question") and c != "question-set-question":
            return c[: -len("-question")]
    return None


def detect_activity_type(page: Page) -> ActivityType:
    slug = _activity_slug(page)
    activity = _SLUG_TO_TYPE.get(slug, ActivityType.UNKNOWN) if slug else ActivityType.UNKNOWN

    if activity == ActivityType.UNKNOWN:
        # Fallback for Animation: the outer container's class slug isn't
        # confirmed yet (only the internal Start/Play controls are), so
        # detect it by the CONFIRMED control markup instead.
        if page.locator("button.start-button").count() > 0:
            return ActivityType.ANIMATION

    return activity


def find_question_containers(page: Page) -> list[Locator]:
    """A ZyBooks section page stacks multiple activities in document order —
    this returns each `.question-set-question` root, one per activity, so
    the caller can process the whole page instead of only the first one."""
    containers = page.locator(".question-set-question")
    return [containers.nth(i) for i in range(containers.count())]


def container_activity_type(container: Locator) -> ActivityType:
    """Same slug logic as detect_activity_type, but reads the class list off
    a specific container element directly rather than searching the page for
    the first match — needed once there's more than one question on screen."""
    classes = (container.get_attribute("class") or "").split()
    for c in classes:
        if c.endswith("-question") and c != "question-set-question":
            slug = c[: -len("-question")]
            return _SLUG_TO_TYPE.get(slug, ActivityType.UNKNOWN)
    return ActivityType.UNKNOWN
