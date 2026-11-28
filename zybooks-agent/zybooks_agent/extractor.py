"""Content Extraction — pull question text, choices, starter code, tables.

extract_multiple_choice is CONFIRMED against real markup. The rest are still
placeholders (same caveat as detector.py) pending one more real example each.
"""
from playwright.sync_api import Locator, Page

from .detector import ActivityType


def extract_prompt_text(page: Page) -> str:
    # CONFIRMED: <div class="setup flex-row"><div class="text" id="...">TEXT</div></div>
    return page.locator(".question .setup .text").first.inner_text().strip()


def extract_multiple_choice(page: Page) -> dict:
    # CONFIRMED structure:
    #   [role="radiogroup"].question-choices > .zb-radio-button > input[type=radio] + label
    choice_rows = page.locator(".zb-radio-button")
    choices = [choice_rows.nth(i).locator("label").inner_text().strip()
               for i in range(choice_rows.count())]
    return {
        "prompt": extract_prompt_text(page),
        "choices": choices,
    }


def extract_fill_in_blank(page: Page) -> dict:
    return {
        "prompt": extract_prompt_text(page),
        "blank_count": page.locator("input.zb-blank").count(),
    }


def extract_coding(page: Page) -> dict:
    return {
        "prompt": extract_prompt_text(page),
        "starter_code": page.locator(".CodeMirror, .monaco-editor").inner_text(),
    }


def extract_data_question(page: Page) -> dict:
    table_html = page.locator("table.zb-dataset").inner_html()
    return {
        "prompt": extract_prompt_text(page),
        "table_html": table_html,
    }


_EXTRACTORS = {
    ActivityType.MULTIPLE_CHOICE: extract_multiple_choice,
    ActivityType.FILL_IN_BLANK: extract_fill_in_blank,
    ActivityType.CODING: extract_coding,
    ActivityType.DATA_QUESTION: extract_data_question,
}


def extract(page: Page, activity_type: ActivityType) -> dict:
    fn = _EXTRACTORS.get(activity_type)
    if fn is None:
        return {"prompt": extract_prompt_text(page)}
    return fn(page)


def extract_multiple_choice_from(container: Locator) -> dict:
    """Container-scoped twin of extract_multiple_choice, for a page with
    more than one question on it — searches within this specific
    .question-set-question element instead of the whole page."""
    prompt = container.locator(".question .setup .text").first.inner_text().strip()
    choice_rows = container.locator(".zb-radio-button")
    choices, choice_ids = [], []
    for i in range(choice_rows.count()):
        label = choice_rows.nth(i).locator("label")
        choices.append(label.inner_text().strip())
        # CONFIRMED 2026-09-11: each radio carries aria-labelledby pointing at
        # its label's id, so the label id addresses one specific choice
        # exactly. Captured here because it is the ONLY reliable handle: a
        # MathML choice's innerText and textContent are different strings
        # (see interact.submit_multiple_choice_by_label_id), so the text this
        # function returns cannot be used to find the row again.
        choice_ids.append(label.get_attribute("id"))
    return {"prompt": prompt, "choices": choices, "choice_ids": choice_ids}


def extract_matching_from(container: Locator) -> dict:
    """CONFIRMED structure (a .zb-sortable matching activity, a different
    outer wrapper than MC's .question-set-question, same pattern as
    Animation): a term bank of draggable .zb-sortable-item.definition-match-term
    elements, and a list of .definition-row, each holding one drop target
    (.term-bucket) and the .definition text it needs to be matched to."""
    terms = []
    term_items = container.locator(".zb-sortable-item.definition-match-term")
    for i in range(term_items.count()):
        item = term_items.nth(i)
        terms.append({"text": item.inner_text().strip(), "data_id": item.get_attribute("data-id")})

    rows = []
    row_els = container.locator(".definition-row")
    for i in range(row_els.count()):
        definition_text = row_els.nth(i).locator(".definition").inner_text().strip()
        rows.append({"definition_text": definition_text, "row_index": i})

    return {"terms": terms, "rows": rows}
