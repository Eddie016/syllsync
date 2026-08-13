"""
ParsedSyllabus (possibly multiple, one per uploaded course) -> .ics file(s)
importable into Apple Calendar.

- Recurring weekly meetings become one VEVENT with an RRULE (FREQ=WEEKLY;
  BYDAY=...;UNTIL=...) plus EXDATE entries for any exception dates (breaks,
  cancelled classes).
- Exams / deadlines / other one-off items become individual VEVENTs.
- Every event gets a real TZID (not naive/UTC-shifted times) so Apple
  Calendar shows the times the student actually expects, regardless of
  which timezone the importing device is set to.
- LOCATION is only set when we actually have one (e.g. async online courses
  correctly get no location rather than an empty string).

Export modes (see project memory for why both exist -- Apple Calendar's
import dialog only lets you pick ONE destination calendar per .ics file, so
users who want per-course colors/visibility need one file per course):
- `build_ics`: everything merged into a single .ics.
- `build_ics_per_course` + `build_zip`: one .ics per course, each carrying
  an X-WR-CALNAME hint, packaged into a zip with an import checklist.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar, Event
from icalendar.prop import vRecur

from app.models.schema import ParsedSyllabus, RecurringEvent, SingleEvent

PRODID = "-//SyllSync//syllabus-to-ics//EN"

_DEFAULT_DEADLINE_REMINDER_MINUTES = 24 * 60  # 1 day before, for exams/deadlines


def _localize(d: date, t: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, t, tzinfo=tz)


def _add_recurring_event(cal: Calendar, course_title: str, rec: RecurringEvent, tz: ZoneInfo) -> None:
    if rec.range_start is None or rec.range_end is None:
        # Caller/UI is responsible for requiring these before export; we
        # simply skip rather than emitting a bogus one-off or open-ended
        # recurrence if they're somehow still missing.
        return

    event = Event()
    event.add("summary", f"{course_title} — {rec.title}" if rec.title else course_title)
    event.add("dtstart", _localize(rec.range_start, rec.start_time, tz))
    event.add("dtend", _localize(rec.range_start, rec.end_time, tz))
    if rec.location:
        event.add("location", rec.location)

    byday = [d.value for d in rec.days_of_week]
    # RFC 5545: when DTSTART is a local date-time (has a TZID), RRULE's
    # UNTIL must be expressed in UTC, not floating local time -- otherwise
    # strict clients (Google Calendar in particular) can reject or
    # misinterpret the recurrence's end date.
    until_utc = _localize(rec.range_end, rec.end_time, tz).astimezone(timezone.utc)
    event.add("rrule", vRecur({"FREQ": "WEEKLY", "BYDAY": byday, "UNTIL": until_utc}))

    for ex_date in rec.exception_dates:
        # EXDATE must match the recurrence's start time-of-day to reliably
        # cancel that instance in Apple Calendar.
        event.add("exdate", _localize(ex_date, rec.start_time, tz))

    event.add("uid", f"{course_title}-{rec.title}-recurring@syllsync".replace(" ", "_"))
    cal.add_component(event)


def _add_single_event(cal: Calendar, course_title: str, ev: SingleEvent, tz: ZoneInfo) -> None:
    event = Event()
    event.add("summary", f"{course_title} — {ev.title}" if ev.title else course_title)

    if ev.all_day or ev.start_time is None:
        event.add("dtstart", ev.date)
        event.add("dtend", ev.date)
    else:
        end_time = ev.end_time or ev.start_time
        event.add("dtstart", _localize(ev.date, ev.start_time, tz))
        event.add("dtend", _localize(ev.date, end_time, tz))

    if ev.location:
        event.add("location", ev.location)

    if ev.type.value in ("exam", "deadline"):
        alarm = Alarm()
        alarm.add("action", "DISPLAY")
        alarm.add("description", event.get("summary"))
        alarm.add("trigger", -timedelta(minutes=_DEFAULT_DEADLINE_REMINDER_MINUTES))
        event.add_component(alarm)

    uid_bits = f"{course_title}-{ev.title}-{ev.date.isoformat()}".replace(" ", "_")
    event.add("uid", f"{uid_bits}@syllsync")
    cal.add_component(event)


def _new_calendar(calname: str | None = None, caldesc: str | None = None) -> Calendar:
    cal = Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    if calname:
        # X-WR-CALNAME/X-WR-CALDESC are the de-facto (non-standard but
        # widely supported) properties calendar apps use as a suggested
        # name when *subscribing* to a feed. For a plain file import Apple
        # Calendar still makes you pick/create the destination calendar
        # yourself, but this is a harmless, useful hint either way.
        cal.add("x-wr-calname", calname)
    if caldesc:
        cal.add("x-wr-caldesc", caldesc)
    return cal


def _populate(cal: Calendar, syllabus: ParsedSyllabus) -> None:
    tz = ZoneInfo(syllabus.course.timezone)
    title = syllabus.course.name
    for rec in syllabus.recurring_events:
        _add_recurring_event(cal, title, rec, tz)
    for ev in syllabus.single_events:
        _add_single_event(cal, title, ev, tz)


def build_ics(syllabi: list[ParsedSyllabus]) -> bytes:
    """Single merged .ics containing every course's events."""
    names = ", ".join(s.course.name for s in syllabi)
    cal = _new_calendar(calname="SyllSync", caldesc=names)
    for syllabus in syllabi:
        _populate(cal, syllabus)
    cal.add_missing_timezones()
    return cal.to_ical()


def _slugify(name: str) -> str:
    slug = re.sub(r"[^\w\-]+", "_", name).strip("_")
    return slug or "course"


def build_ics_per_course(syllabi: list[ParsedSyllabus]) -> dict[str, bytes]:
    """One .ics per course, keyed by a filesystem-safe filename (no .ics ext)."""
    out: dict[str, bytes] = {}
    used_names: set[str] = set()
    for syllabus in syllabi:
        calname = syllabus.course.code or syllabus.course.name
        cal = _new_calendar(calname=calname, caldesc=syllabus.course.name)
        _populate(cal, syllabus)
        cal.add_missing_timezones()

        base = _slugify(calname)
        filename = base
        i = 2
        while filename in used_names:
            filename = f"{base}_{i}"
            i += 1
        used_names.add(filename)
        out[filename] = cal.to_ical()
    return out


def build_zip(syllabi: list[ParsedSyllabus]) -> bytes:
    """Zip of one .ics per course plus a plain-text import checklist, since
    Apple Calendar's import dialog only accepts one destination calendar per
    file -- the checklist tells the user exactly which calendar to create/
    pick for each file, once, at the start of the semester."""
    per_course = build_ics_per_course(syllabi)

    lines = [
        "SyllSync import checklist",
        "==========================",
        "Apple Calendar's import dialog only lets you pick ONE destination",
        "calendar per file, so import these one at a time. For each file:",
        "1. In Calendar, create a new calendar named after the course (or",
        "   reuse one), matching the suggested name below.",
        "2. Double-click the .ics file and choose that calendar in the",
        "   'Add to' dropdown.",
        "",
    ]
    for filename, syllabus in zip(per_course.keys(), syllabi):
        suggested = syllabus.course.code or syllabus.course.name
        lines.append(f"- {filename}.ics  ->  create/choose calendar: \"{suggested}\"")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for filename, data in per_course.items():
            zf.writestr(f"{filename}.ics", data)
        zf.writestr("IMPORT_INSTRUCTIONS.txt", "\n".join(lines))
    return buf.getvalue()
