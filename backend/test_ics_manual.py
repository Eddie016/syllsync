"""
Manual end-to-end smoke test: hand-build ParsedSyllabus objects that match
what the LLM parser *should* produce for the 3 real sample PDFs (see project
memory samples.md), then run them through ics_builder and sanity check the
resulting .ics both structurally (re-parse with `icalendar`) and by eye.

This exists because we don't have a live Anthropic API key in this sandbox
to exercise llm_parser.py end-to-end (BYOK) -- this script isolates and
proves out the other half of the pipeline (schema -> ICS) independently,
using data a human already verified by reading the source PDFs.
"""
from datetime import date, time

from app.ics_builder import build_ics, build_zip
from app.term_guard import IssueLevel, apply_term_guard_all
from app.models.schema import (
    Confidence,
    CourseInfo,
    EventType,
    ParsedSyllabus,
    RecurringEvent,
    SingleEvent,
    Weekday,
)

math421 = ParsedSyllabus(
    course=CourseInfo(
        name="MATH 421-002: Theory of Single Variable Calculus",
        code="MATH 421",
        term="Fall 2025",
        school="UW-Madison",
        instructor="Grace Work",
        instructor_email="grace.work@wisc.edu",
        timezone="America/Chicago",
        # Not stated anywhere in the syllabus itself -- this simulates the
        # user filling these in via the review UI's required term-window
        # field, which term_guard then uses to bound the recurring lecture.
        term_start=date(2025, 9, 3),
        term_end=date(2025, 12, 19),
    ),
    recurring_events=[
        RecurringEvent(
            title="Lecture",
            days_of_week=[Weekday.MO, Weekday.WE, Weekday.FR],
            start_time=time(9, 55),
            end_time=time(10, 45),
            location="Van Vleck B123",
            # Deliberately NOT set here -- term_guard should fill these in
            # from course.term_start/term_end below.
            range_start=None,
            range_end=None,
            exception_dates=[date(2025, 11, 26), date(2025, 11, 28)],  # MW that week off
            confidence=Confidence.HIGH,
        ),
    ],
    single_events=[
        SingleEvent(
            type=EventType.EXAM,
            title="Midterm 1",
            date=date(2025, 10, 15),
            start_time=time(17, 45),
            end_time=time(19, 45),
            confidence=Confidence.HIGH,
            source_snippet="You will take two evening midterm exams on October 15 and November 12, 5:45 pm – 7:45 pm.",
        ),
        SingleEvent(
            type=EventType.EXAM,
            title="Midterm 2",
            date=date(2025, 11, 12),
            start_time=time(17, 45),
            end_time=time(19, 45),
            confidence=Confidence.HIGH,
        ),
        SingleEvent(
            type=EventType.EXAM,
            title="Final Exam",
            date=date(2025, 12, 15),
            start_time=time(17, 5),
            end_time=time(19, 5),
            confidence=Confidence.HIGH,
            source_snippet="scheduled (by the registrar's office) for Monday, December 15, 5:05 pm – 7:05 pm",
        ),
    ],
    notes=["Exam room not stated in the document -- confirm before relying on it."],
)

cs400 = ParsedSyllabus(
    course=CourseInfo(
        name="COMPSCI 400: Programming III",
        code="COMPSCI 400",
        term="SP26",
        school="UW-Madison",
        timezone="America/Chicago",
    ),
    recurring_events=[],  # not present in this document at all
    single_events=[
        SingleEvent(
            type=EventType.EXAM,
            title="Midterm Exam",
            date=date(2026, 3, 17),
            start_time=time(17, 45),
            confidence=Confidence.HIGH,
            source_snippet="The Midterm exam this semester is scheduled for Tuesday 03/17 at 5:45pm",
        ),
        SingleEvent(
            type=EventType.EXAM,
            title="Final Exam",
            date=date(2026, 5, 5),
            start_time=time(17, 5),
            confidence=Confidence.HIGH,
            source_snippet="the Final exam is scheduled for Tuesday 05/05 at 5:05pm",
        ),
    ],
    notes=[
        "This document is the Canvas 'Policies and Grading' page, not the full syllabus -- "
        "weekly lecture meeting time/location is not stated here (a separate official syllabus "
        "Google Doc is linked instead).",
        "Weekly assignment due dates are described in prose (Tuesday release / following "
        "Wednesday due, Saturday midweek project checkpoint) rather than explicit dates -- "
        "low confidence, not auto-expanded into single_events; recommend manual entry.",
    ],
)

cs544 = ParsedSyllabus(
    course=CourseInfo(
        name="COMPSCI 544: Intro to Big Data Systems",
        code="COMPSCI 544",
        term="Summer 2026",
        school="UW-Madison",
        timezone="America/Chicago",
    ),
    recurring_events=[],  # fully asynchronous online course, no synchronous meetings
    single_events=[
        SingleEvent(type=EventType.DEADLINE, title="Quiz 1", date=date(2026, 6, 14), all_day=True),
        SingleEvent(type=EventType.DEADLINE, title="P1", date=date(2026, 6, 15), all_day=True),
        SingleEvent(
            type=EventType.OTHER,
            title="Skill Demo 1",
            date=date(2026, 6, 23),
            start_time=time(16, 0),
            end_time=time(16, 30),
            confidence=Confidence.HIGH,
            source_snippet="Skill Demo 1 ... 4pm to 4:30pm",
        ),
        SingleEvent(type=EventType.DEADLINE, title="Quiz 2", date=date(2026, 6, 21), all_day=True),
        SingleEvent(type=EventType.DEADLINE, title="P2", date=date(2026, 6, 22), all_day=True),
        SingleEvent(type=EventType.DEADLINE, title="Worksheet 1", date=date(2026, 6, 22), all_day=True),
    ],
    notes=["Fully asynchronous online course -- no physical location for any event."],
)

# --- term_guard demo: prove the clamp + out-of-window flagging both work ---
# Two synthetic cases, not part of the 3 real files:
demo_blocking = ParsedSyllabus(
    course=CourseInfo(name="DEMO A: no term window set at all"),
    recurring_events=[
        RecurringEvent(
            title="Recitation (no range on the event, no course term window either)",
            days_of_week=[Weekday.TU],
            start_time=time(10, 0),
            end_time=time(10, 50),
        ),
    ],
)
demo_warning = ParsedSyllabus(
    course=CourseInfo(
        name="DEMO B: term window set, but an exam date is outside it",
        term_start=date(2025, 9, 3),
        term_end=date(2025, 12, 19),
    ),
    single_events=[
        SingleEvent(
            type=EventType.EXAM,
            title="Final Exam (wrong year, simulating a parsing slip)",
            date=date(2026, 12, 15),  # should've been 2025
        ),
    ],
)

clamped_all, issues = apply_term_guard_all([math421, cs400, cs544, demo_blocking, demo_warning])
print("\n=== term_guard issues ===")
for issue in issues:
    print(f"[{issue.level.value.upper()}] {issue.course_name}: {issue.message}")

math421, cs400, cs544, _demo_b, _demo_w = clamped_all
print()

ics_bytes = build_ics([math421, cs400, cs544])
out_path = "/tmp/synctest/syllsync_test.ics"
with open(out_path, "wb") as f:
    f.write(ics_bytes)

print(f"Wrote {len(ics_bytes)} bytes to {out_path}")

zip_bytes = build_zip([math421, cs400, cs544])
zip_path = "/tmp/synctest/syllsync_percourse.zip"
with open(zip_path, "wb") as f:
    f.write(zip_bytes)
print(f"Wrote {len(zip_bytes)} bytes to {zip_path}")

import zipfile

from icalendar import Calendar

with zipfile.ZipFile(zip_path) as zf:
    print("zip contents:", zf.namelist())
    for name in zf.namelist():
        if name.endswith(".ics"):
            data = zf.read(name)
            sub_cal = Calendar.from_ical(data)
            n_events = len([c for c in sub_cal.walk() if c.name == "VEVENT"])
            print(f"  {name}: X-WR-CALNAME={sub_cal.get('x-wr-calname')!r}, {n_events} VEVENTs, round-trip OK")

# Round-trip validation: re-parse the merged file and check it's sane.
cal = Calendar.from_ical(ics_bytes)
events = [c for c in cal.walk() if c.name == "VEVENT"]
print(f"Parsed back {len(events)} VEVENTs")
for e in events:
    rrule = e.get("rrule")
    exdates = e.get("exdate")
    print(
        "-",
        str(e.get("summary")),
        "| start:", e.get("dtstart").dt,
        "| location:", e.get("location"),
        "| rrule:", dict(rrule) if rrule else None,
        "| exdate:", (exdates.dts if hasattr(exdates, "dts") else exdates) if exdates else None,
    )
