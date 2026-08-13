"""
Structured data model that the LLM extraction step must produce, and that the
review UI edits before ICS generation.

Design notes (see project memory samples.md for the real-syllabus edge cases
that shaped this):
- Every location/time field that isn't guaranteed to exist is Optional —
  some courses (async online) have no physical location at all, and some
  "syllabus" documents don't contain the weekly meeting time/location at all.
- `confidence` + `source_snippet` on single events let the review UI flag
  low-confidence extractions (e.g. deadlines described in prose rather than
  a table) for the user to double check, instead of silently trusting them.
- `recurring_events` use day-of-week + start/end date + exception dates
  rather than raw RRULE strings, so the review UI can render/edit them as
  plain fields; ics_builder.py is responsible for turning this into RRULE.
"""
from __future__ import annotations

from datetime import date, time
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Weekday(str, Enum):
    MO = "MO"
    TU = "TU"
    WE = "WE"
    TH = "TH"
    FR = "FR"
    SA = "SA"
    SU = "SU"


class EventType(str, Enum):
    EXAM = "exam"
    DEADLINE = "deadline"
    OTHER = "other"


class Confidence(str, Enum):
    HIGH = "high"
    LOW = "low"


class CourseInfo(BaseModel):
    name: str
    code: Optional[str] = None
    term: Optional[str] = None
    school: Optional[str] = None
    instructor: Optional[str] = None
    instructor_email: Optional[str] = None
    # IANA timezone, e.g. "America/Chicago". This is a *default guess* the
    # LLM makes from the school/address in the document; always shown for
    # user confirmation in the review step, never silently trusted.
    timezone: str = "America/Chicago"
    # The authoritative "nothing for this course happens outside this
    # window" bounds. The LLM may pre-fill these as a guess if the syllabus
    # states them, but the review UI treats them as a required, prominently
    # editable field -- term_guard.py uses them to hard-clamp recurring
    # event ranges and flag any single event that falls outside the window,
    # so a bad date extraction (wrong year, hallucinated date) can't produce
    # an event far outside the actual semester.
    term_start: Optional[date] = None
    term_end: Optional[date] = None
    # Immutable snapshot of whatever the LLM found stated in the document
    # itself, taken once right after parsing, before term_start/term_end
    # above get overwritten by defaults/user input. term_guard.py compares
    # the CURRENT term_start/term_end against these on every validate/export
    # call (not just once at parse time) so a "your date conflicts with the
    # document" warning correctly disappears once the user actually
    # resolves it, instead of being frozen text from the moment of upload.
    document_term_start: Optional[date] = None
    document_term_end: Optional[date] = None


class BreakRange(BaseModel):
    """A raw break/holiday date range exactly as stated in the syllabus
    (e.g. "Nov 27-30: Thanksgiving"). Deliberately NOT the list of specific
    class dates to skip -- figuring out which days-of-week fall inside this
    range is deterministic date arithmetic, not something to ask an LLM to
    compute (see project memory samples.md / architecture.md: the model
    reliably gets weekday-of-date wrong, e.g. calling Nov 27 2025 a Monday
    when it's a Thursday). `expand_breaks_to_exceptions()` in term_guard.py
    does that computation in code instead.
    """

    start: date
    end: date
    label: Optional[str] = None


class RecurringEvent(BaseModel):
    title: str
    days_of_week: list[Weekday]
    start_time: time
    end_time: time
    location: Optional[str] = None
    # The semester/term date range this recurrence spans. Often NOT stated
    # in the syllabus itself -- if missing, leave None and let the review
    # step require the user to fill it in before ICS export.
    range_start: Optional[date] = None
    range_end: Optional[date] = None
    # Raw break/holiday ranges as stated in the document (see BreakRange).
    breaks: list[BreakRange] = Field(default_factory=list)
    # Specific individual no-class dates, for the rarer case where the
    # syllabus lists exact dates rather than a range (e.g. "no class Oct 3").
    # Both this and `breaks` feed into the final EXDATE list; see
    # term_guard.expand_breaks_to_exceptions.
    exception_dates: list[date] = Field(default_factory=list)
    confidence: Confidence = Confidence.HIGH
    source_snippet: Optional[str] = None


class SingleEvent(BaseModel):
    type: EventType
    title: str
    date: date
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    all_day: bool = False
    location: Optional[str] = None
    confidence: Confidence = Confidence.HIGH
    source_snippet: Optional[str] = None


class ParsedSyllabus(BaseModel):
    course: CourseInfo
    recurring_events: list[RecurringEvent] = Field(default_factory=list)
    single_events: list[SingleEvent] = Field(default_factory=list)
    # Anything the parser noticed it could NOT find (e.g. "meeting time not
    # in this document") so the review UI can surface it as an explicit gap
    # rather than a silent omission.
    notes: list[str] = Field(default_factory=list)
