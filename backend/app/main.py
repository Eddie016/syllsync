"""
FastAPI app. Two endpoints, no auth, no database, nothing persisted beyond
the lifetime of a single request:

- POST /api/parse  : PDFs (+ BYOK api_key + a term window applied to every
  uploaded course by default) -> parsed, term-guarded syllabi as JSON for
  the frontend's review screen.
- POST /api/export : the (possibly user-edited) syllabi JSON -> an .ics
  (merged) or a .zip (one .ics per course) file.

The uploaded PDF bytes and the Anthropic API key only ever exist in memory
for the duration of a request; nothing is written to disk or a database.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.ics_builder import build_ics, build_zip
from app.models.schema import ParsedSyllabus
from app.parsers.llm_parser import parse_syllabus
from app.parsers.pdf_extract import extract
from app.term_guard import apply_term_guard_all, resolve_term_end, resolve_term_start

app = FastAPI(title="SyllSync")

# Local dev only; a real deployment would restrict this to its own frontend
# origin. No cookies/credentials are used, so this doesn't widen any
# meaningful attack surface -- there's no session state to steal.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ParseResponse(BaseModel):
    syllabi: list[ParsedSyllabus]
    issues: list[dict]


@app.post("/api/parse", response_model=ParseResponse)
async def api_parse(
    files: list[UploadFile],
    api_key: str = Form(...),
    term_start: str | None = Form(None),
    term_end: str | None = Form(None),
):
    if not api_key.strip():
        raise HTTPException(400, "Missing Anthropic API key.")
    if not files:
        raise HTTPException(400, "No files uploaded.")

    syllabi: list[ParsedSyllabus] = []
    for f in files:
        pdf_bytes = await f.read()
        try:
            extraction = extract(pdf_bytes)
            parsed = parse_syllabus(extraction.markdown, extraction.scanned_pages, api_key=api_key)
        except Exception as e:  # noqa: BLE001 -- surfaced to the user per-file
            raise HTTPException(422, f"Failed to parse {f.filename}: {e}") from e

        # term_start: the user's batch-wide value is authoritative when
        # given (assumed deliberate/precise), but if it conflicts with a
        # start date the document itself states, that's flagged rather than
        # silently overwritten. Both fields are optional up front -- if the
        # user doesn't type one in, term_start falls back to the document's
        # own value, then to today's date (see resolve_term_start).
        user_term_start = date.fromisoformat(term_start) if term_start else None
        resolved_start, start_note = resolve_term_start(parsed, user_term_start)
        parsed.course.term_start = resolved_start
        if start_note:
            parsed.notes.append(start_note)

        # term_end: priority is (1) what the user typed in for this batch
        # (flagged if it conflicts with the document), (2) whatever the
        # document itself stated, (3) inferred from this course's own Final
        # Exam date -- nothing meaningful should happen after it, so it's a
        # far better default than leaving the window open-ended. Only if
        # none of those exist do we leave it unset and say so in the notes.
        user_term_end = date.fromisoformat(term_end) if term_end else None
        resolved_end, end_note = resolve_term_end(parsed, user_term_end)
        parsed.course.term_end = resolved_end
        if end_note:
            parsed.notes.append(end_note)

        syllabi.append(parsed)

    clamped, issues = apply_term_guard_all(syllabi)
    return ParseResponse(
        syllabi=clamped,
        issues=[{"level": i.level.value, "course": i.course_name, "message": i.message} for i in issues],
    )


class ExportRequest(BaseModel):
    syllabi: list[ParsedSyllabus]
    mode: Literal["merged", "per_course"] = "merged"


@app.post("/api/export")
async def api_export(req: ExportRequest):
    clamped, issues = apply_term_guard_all(req.syllabi)
    blocking = [i for i in issues if i.level.value == "blocking"]
    if blocking:
        raise HTTPException(
            400,
            detail={
                "message": "Some courses are missing information required to export safely.",
                "issues": [{"course": i.course_name, "message": i.message} for i in blocking],
            },
        )

    if req.mode == "merged":
        data = build_ics(clamped)
        return Response(
            content=data,
            media_type="text/calendar",
            headers={"Content-Disposition": 'attachment; filename="syllsync.ics"'},
        )
    else:
        data = build_zip(clamped)
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="syllsync_courses.zip"'},
        )


# Serve the vanilla-JS frontend as static files at the root. Resolved
# relative to this file, not the process's CWD, so `uvicorn app.main:app`
# works regardless of where it's launched from.
_FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
