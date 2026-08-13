"""
Hard safety net around CourseInfo.term_start/term_end.

Motivation: syllabus PDFs frequently don't state the semester's actual
start/end dates at all (see project memory samples.md), and even when the
LLM does infer one, a bad extraction (wrong year, hallucinated date) could
otherwise silently produce a recurring event or one-off event far outside
the real semester. This module makes the user-confirmed term window in the
review UI the authoritative bound:

- Recurring events get their range CLAMPED to the term window (intersected
  with whatever range the syllabus itself specified, if any). A recurring
  event with no determinable range at all (neither its own range nor a
  course-level term window) is reported as blocking, not silently dropped.
- Single events (exams/deadlines) falling outside the term window are
  flagged as warnings rather than silently dropped -- being outside the
  window is a strong signal of a parsing error and should be shown to the
  user, not hidden.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum

from app.models.schema import EventType, ParsedSyllabus, RecurringEvent, Weekday

# Python's date.weekday(): Monday=0 ... Sunday=6.
_WEEKDAY_INDEX = {
    Weekday.MO: 0,
    Weekday.TU: 1,
    Weekday.WE: 2,
    Weekday.TH: 3,
    Weekday.FR: 4,
    Weekday.SA: 5,
    Weekday.SU: 6,
}


def expand_breaks_to_exceptions(rec: RecurringEvent) -> list[date]:
    """Deterministically compute every date that must be excluded from this
    recurrence: any day within one of `rec.breaks`'s date ranges whose
    weekday is one of `rec.days_of_week`, plus whatever's directly listed in
    `rec.exception_dates`. This intentionally never asks an LLM to reason
    about which specific dates fall on which weekday -- that's exactly the
    kind of date arithmetic it gets wrong (see BreakRange's docstring)."""
    target_weekdays = {_WEEKDAY_INDEX[d] for d in rec.days_of_week}
    dates: set[date] = set(rec.exception_dates)

    for br in rec.breaks:
        if br.end < br.start:
            continue
        current = br.start
        # Bounded by construction (real syllabus breaks are days/weeks, not
        # years), but guard against a malformed huge range regardless.
        max_days = 400
        count = 0
        while current <= br.end and count < max_days:
            if current.weekday() in target_weekdays:
                dates.add(current)
            current += timedelta(days=1)
            count += 1

    return sorted(dates)


def infer_term_end_from_final_exam(syllabus: ParsedSyllabus) -> date | None:
    """The single most reliable natural anchor for "when does this course's
    calendar stop mattering" is its final exam -- it's almost always stated
    explicitly and with high confidence, and by definition nothing
    calendar-relevant should occur after it. Used as the term_end DEFAULT
    (see resolve_term_end's priority order) when neither the user nor the
    document supplies one directly. If a course lists more than one
    "final"-labeled exam event (rare), the latest date wins so the window
    isn't clamped before all of them."""
    candidates = [
        ev.date
        for ev in syllabus.single_events
        if ev.type == EventType.EXAM and "final" in ev.title.lower()
    ]
    return max(candidates) if candidates else None


def _resolve_with_conflict_check(
    user_override: date | None, document_value: date | None, field_label: str
) -> tuple[date | None, str | None]:
    """Shared logic for term_start/term_end: the user's own value is always
    authoritative when given (this is their semester, they get final say),
    but if it DISAGREES with a value the document itself stated, that's
    surfaced as a warning instead of being silently overwritten -- a wrong
    date the user typed (fat-fingered, wrong year, guessed) is exactly the
    kind of thing that should be caught, not swallowed."""
    if user_override is not None:
        if document_value is not None and document_value != user_override:
            return user_override, (
                f"You set {field_label} to {user_override}, but the document itself states "
                f"{document_value} -- using your value. Double-check this is intentional."
            )
        return user_override, None
    if document_value is not None:
        return document_value, None
    return None, None


def resolve_term_start(
    syllabus: ParsedSyllabus, user_override: date | None, today: date | None = None
) -> tuple[date | None, str | None]:
    """Priority for a course's term_start: (1) the user's value (flagged if
    it conflicts with what the document states -- when someone bothers to
    type a date in, it's assumed to be a deliberate, precise choice), (2)
    the document's own stated value, (3) today's date. There's no reliable
    in-document anchor for "first day of class" the way a Final Exam anchors
    term_end, so rather than blocking on a required field, defaulting to
    "today" is the practical choice: it naturally excludes recurring
    meetings that already happened without the user having to think about
    it, and it's shown editable in the review screen either way. `today` is
    injectable for testing; defaults to the real current date."""
    resolved, note = _resolve_with_conflict_check(user_override, syllabus.course.term_start, "term start")
    if resolved is not None:
        return resolved, note
    today = today or date.today()
    return today, f"Term start date defaulted to today ({today}) since none was found in the document or provided."


def resolve_term_end(syllabus: ParsedSyllabus, user_override: date | None) -> tuple[date | None, str | None]:
    """Priority order for a course's term_end: (1) the user's value (flagged
    if it conflicts with what the document states), (2) a value the LLM
    found directly stated in the document, (3) inferred from a Final Exam
    event, (4) none -- caller is responsible for surfacing that as something
    to fix. Returns (resolved_date, note) where `note` explains a default or
    a conflict, for display in the review UI."""
    resolved, note = _resolve_with_conflict_check(user_override, syllabus.course.term_end, "term end")
    if resolved is not None:
        return resolved, note
    inferred = infer_term_end_from_final_exam(syllabus)
    if inferred is not None:
        return inferred, f"Term end date defaulted to the Final Exam date ({inferred})."
    return None, (
        "No term end date available -- no Final Exam was found in this document and none was "
        "provided. Set one manually if this course has recurring meetings or you want dates "
        "outside the semester flagged."
    )


class IssueLevel(str, Enum):
    BLOCKING = "blocking"  # ICS export should not proceed until resolved
    WARNING = "warning"  # exported, but the user should look at it


@dataclass
class TermIssue:
    level: IssueLevel
    course_name: str
    message: str


def _clamp_range(
    rec: RecurringEvent, term_start: date | None, term_end: date | None
) -> tuple[date | None, date | None]:
    start = rec.range_start
    end = rec.range_end
    if term_start is not None:
        start = term_start if start is None else max(start, term_start)
    if term_end is not None:
        end = term_end if end is None else min(end, term_end)
    return start, end


def _document_conflict_issues(course, name: str) -> list[TermIssue]:
    """Live re-check of the current term_start/term_end against the immutable
    document_term_start/document_term_end snapshot taken at parse time (see
    CourseInfo docstring). Unlike the one-shot note that used to be baked
    into `notes` at parse time, this runs on every apply_term_guard call
    (i.e. every /api/validate and /api/export), so editing the date away
    from conflict in the review UI makes the warning disappear immediately,
    and editing it back into conflict makes it reappear -- both directions
    stay live instead of only ever shrinking."""
    found: list[TermIssue] = []
    pairs = (
        (course.term_start, course.document_term_start, "term start"),
        (course.term_end, course.document_term_end, "term end"),
    )
    for current, document_value, field_label in pairs:
        if current is not None and document_value is not None and current != document_value:
            found.append(
                TermIssue(
                    level=IssueLevel.WARNING,
                    course_name=name,
                    message=(
                        f"You set {field_label} to {current}, but the document itself states "
                        f"{document_value} -- using your value. Double-check this is intentional."
                    ),
                )
            )
    return found


def apply_term_guard(syllabus: ParsedSyllabus) -> tuple[ParsedSyllabus, list[TermIssue]]:
    """Returns a (possibly-clamped) copy of the syllabus plus any issues found."""
    issues: list[TermIssue] = []
    course = syllabus.course
    name = course.name

    issues.extend(_document_conflict_issues(course, name))

    new_recurring: list[RecurringEvent] = []
    for rec in syllabus.recurring_events:
        start, end = _clamp_range(rec, course.term_start, course.term_end)
        if start is None or end is None:
            issues.append(
                TermIssue(
                    level=IssueLevel.BLOCKING,
                    course_name=name,
                    message=(
                        f'"{rec.title}" has no way to determine when its weekly recurrence '
                        f"should start/end -- the syllabus didn't state a range and no term "
                        f"start/end date has been set for this course. Set the course's term "
                        f"start/end date before exporting."
                    ),
                )
            )
            new_recurring.append(rec)
            continue

        if start > end:
            issues.append(
                TermIssue(
                    level=IssueLevel.BLOCKING,
                    course_name=name,
                    message=(
                        f'"{rec.title}": after clamping to the term window '
                        f"({course.term_start} to {course.term_end}), the recurrence range is "
                        f"empty (starts after it ends). Check the term dates and the syllabus's "
                        f"own stated range."
                    ),
                )
            )
            new_recurring.append(rec)
            continue

        if (rec.range_start, rec.range_end) != (start, end):
            issues.append(
                TermIssue(
                    level=IssueLevel.WARNING,
                    course_name=name,
                    message=(
                        f'"{rec.title}" recurrence range clamped to your term window: '
                        f"{start} to {end} (was {rec.range_start} to {rec.range_end})."
                    ),
                )
            )

        computed_exceptions = expand_breaks_to_exceptions(rec)
        new_recurring.append(
            rec.model_copy(
                update={
                    "range_start": start,
                    "range_end": end,
                    "exception_dates": computed_exceptions,
                }
            )
        )

    for ev in syllabus.single_events:
        if course.term_start and ev.date < course.term_start:
            issues.append(
                TermIssue(
                    level=IssueLevel.WARNING,
                    course_name=name,
                    message=(
                        f'"{ev.title}" on {ev.date} is BEFORE your declared term start '
                        f"({course.term_start}) -- double-check this date, it often means the "
                        f"year or month was misread."
                    ),
                )
            )
        if course.term_end and ev.date > course.term_end:
            issues.append(
                TermIssue(
                    level=IssueLevel.WARNING,
                    course_name=name,
                    message=(
                        f'"{ev.title}" on {ev.date} is AFTER your declared term end '
                        f"({course.term_end}) -- double-check this date, it often means the "
                        f"year or month was misread."
                    ),
                )
            )

    clamped = syllabus.model_copy(update={"recurring_events": new_recurring})
    return clamped, issues


def apply_term_guard_all(
    syllabi: list[ParsedSyllabus],
) -> tuple[list[ParsedSyllabus], list[TermIssue]]:
    clamped_list: list[ParsedSyllabus] = []
    all_issues: list[TermIssue] = []
    for syllabus in syllabi:
        clamped, issues = apply_term_guard(syllabus)
        clamped_list.append(clamped)
        all_issues.extend(issues)
    return clamped_list, all_issues
