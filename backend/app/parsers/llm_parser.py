"""
Markdown (+ optional scanned-page images) -> ParsedSyllabus, via a single
forced tool-call to Claude so the response is guaranteed to match our
Pydantic schema instead of us having to hope the model returns clean JSON.

The API key is BYOK: callers pass it in explicitly (from the request in
prod, from .env in local dev) -- this module never reads it from a
hardcoded default or persists it anywhere.
"""
from __future__ import annotations

import base64
import json

import anthropic

from app.models.schema import ParsedSyllabus
from app.parsers.pdf_extract import ExtractedPage

MODEL = "claude-sonnet-4-5"

SYSTEM_PROMPT = """You extract calendar-relevant information from a university course syllabus \
so it can be turned into calendar events. You will be given the syllabus content as Markdown \
(and occasionally page images for pages that had no text layer, i.e. scanned pages).

Rules:
- Only extract information that is actually present in the document. If the weekly meeting \
time/location, the term start/end dates, or any other field is not stated anywhere in the \
document, leave it null/empty and add a short plain-language note to `notes` explaining what's \
missing (e.g. "Weekly meeting time/location not found in this document"). Never guess or invent \
a value for a field you can't find.
- Exam dates and assignment/project deadlines are the highest-priority, must-be-accurate fields. \
Set confidence="low" on any single_event whose date/time you had to infer from prose rather than \
reading it directly (e.g. "due eight days after release" style descriptions), and include a short \
source_snippet quoting the relevant original text so a human reviewer can double check it.
- A course may have NO physical location at all (fully online/async courses) -- leave location \
null rather than inventing a room. A course's exam location and its regular class location are \
often different (or the exam location may not be stated) -- do not assume they match.
- Guess the IANA timezone (e.g. "America/Chicago") from the school name/address if you can \
identify the institution; this is only a default the user will confirm, so make your best guess \
rather than leaving it blank.
- Weekly recurring events need days_of_week, start_time, end_time. Only set range_start/range_end \
if the semester/term start and end dates are actually stated in the document -- otherwise leave \
them null.
- For holiday/break mentions (e.g. "Nov 27-30: Thanksgiving"), put the RAW date range exactly as \
stated into that recurring event's `breaks` field (start/end/label) -- do NOT try to figure out \
yourself which specific weekday-matching dates fall inside the range, that calculation is done in \
code afterwards, not by you. Only use `exception_dates` directly for the rarer case where the \
document names one specific no-class date rather than a range (e.g. "no class Oct 3").
"""


def _build_user_content(markdown: str, scanned_pages: list[ExtractedPage]) -> list[dict]:
    content: list[dict] = [
        {
            "type": "text",
            "text": f"Syllabus content (Markdown extracted from the PDF's text layer):\n\n{markdown}",
        }
    ]
    for page in scanned_pages:
        content.append(
            {
                "type": "text",
                "text": f"Page {page.page_number} had no extractable text layer (likely scanned). "
                f"Here is that page as an image -- read it directly:",
            }
        )
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.b64encode(page.image_png).decode("ascii"),
                },
            }
        )
    return content


def parse_syllabus(
    markdown: str,
    scanned_pages: list[ExtractedPage],
    api_key: str,
) -> ParsedSyllabus:
    client = anthropic.Anthropic(api_key=api_key)

    tool_schema = ParsedSyllabus.model_json_schema()
    # Pydantic emits $defs refs; Anthropic's tool input_schema wants a flat-ish
    # JSON schema but does support $defs/$ref, so we pass it through as-is.
    tool = {
        "name": "record_syllabus",
        "description": "Record the structured calendar data extracted from the syllabus.",
        "input_schema": tool_schema,
    }

    response = client.messages.create(
        model=MODEL,
        max_tokens=8000,
        system=SYSTEM_PROMPT,
        tools=[tool],
        tool_choice={"type": "tool", "name": "record_syllabus"},
        messages=[{"role": "user", "content": _build_user_content(markdown, scanned_pages)}],
    )

    for block in response.content:
        if block.type == "tool_use" and block.name == "record_syllabus":
            return ParsedSyllabus.model_validate(block.input)

    raise RuntimeError("Model did not return a record_syllabus tool call")
