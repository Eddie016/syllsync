"""
Live end-to-end test of llm_parser.py against the 3 real sample syllabi,
using the user's own BYOK Anthropic key from .env (local dev convention --
see app/parsers/llm_parser.py docstring: prod reads this same key from a
per-request field instead, code path is otherwise identical).
"""
import json
import os

from dotenv import load_dotenv

load_dotenv()

from app.parsers.pdf_extract import extract_from_path
from app.parsers.llm_parser import parse_syllabus
from app.term_guard import apply_term_guard  # noqa: F401 (not applied here, just extraction)

API_KEY = os.environ["ANTHROPIC_API_KEY"]

FILES = {
    "math421": "/root/.claude/uploads/a9fd4396-8002-517d-ba5d-d8c79a46ce49/66f940ac-Work_Math_421_2_Fall_2025_Syllabus.pdf",
    "cs400": "/root/.claude/uploads/a9fd4396-8002-517d-ba5d-d8c79a46ce49/7d1019ef-Policies_And_Grading__COMPSCI400__Programming_III_001_SP26.pdf",
    "cs544": "/root/.claude/uploads/a9fd4396-8002-517d-ba5d-d8c79a46ce49/1baaf9d2-Syllabus_for_COMPSCI544__Introduction_to_Big_Data_Systems_001_CII_SU26.pdf",
}

results = {}
for name, path in FILES.items():
    print(f"\n{'=' * 20} {name} {'=' * 20}")
    extraction = extract_from_path(path)
    parsed = parse_syllabus(extraction.markdown, extraction.scanned_pages, api_key=API_KEY)
    results[name] = parsed
    print(json.dumps(parsed.model_dump(mode="json"), indent=2))

with open("/tmp/synctest/llm_parsed_results.json", "w") as f:
    json.dump({k: v.model_dump(mode="json") for k, v in results.items()}, f, indent=2, default=str)
print("\nSaved combined results to /tmp/synctest/llm_parsed_results.json")
