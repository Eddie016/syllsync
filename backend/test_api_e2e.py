"""
End-to-end test of the actual FastAPI app (not just the underlying
modules): upload the 3 real sample PDFs to /api/parse, tweak nothing, then
hit /api/export in both modes. Exercises the exact code path the frontend
will call.
"""
import os

from dotenv import load_dotenv

load_dotenv()

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

FILES = {
    "math421": "/root/.claude/uploads/a9fd4396-8002-517d-ba5d-d8c79a46ce49/66f940ac-Work_Math_421_2_Fall_2025_Syllabus.pdf",
    "cs400": "/root/.claude/uploads/a9fd4396-8002-517d-ba5d-d8c79a46ce49/7d1019ef-Policies_And_Grading__COMPSCI400__Programming_III_001_SP26.pdf",
    "cs544": "/root/.claude/uploads/a9fd4396-8002-517d-ba5d-d8c79a46ce49/1baaf9d2-Syllabus_for_COMPSCI544__Introduction_to_Big_Data_Systems_001_CII_SU26.pdf",
}

files_payload = [("files", (name + ".pdf", open(path, "rb"), "application/pdf")) for name, path in FILES.items()]

resp = client.post(
    "/api/parse",
    data={"api_key": os.environ["ANTHROPIC_API_KEY"], "term_start": "2025-09-03", "term_end": "2025-12-19"},
    files=files_payload,
)

print("parse status:", resp.status_code)
body = resp.json()
if resp.status_code != 200:
    print(body)
    raise SystemExit(1)

print(f"parsed {len(body['syllabi'])} syllabi, {len(body['issues'])} term_guard issues:")
for issue in body["issues"]:
    print(" -", issue)

for s in body["syllabi"]:
    print(f"  {s['course']['name']}: term_start={s['course']['term_start']} term_end={s['course']['term_end']}")

# merged export
resp2 = client.post("/api/export", json={"syllabi": body["syllabi"], "mode": "merged"})
print("\nexport merged status:", resp2.status_code, "bytes:", len(resp2.content))
assert resp2.status_code == 200
with open("/tmp/synctest/api_merged.ics", "wb") as f:
    f.write(resp2.content)

# per-course export
resp3 = client.post("/api/export", json={"syllabi": body["syllabi"], "mode": "per_course"})
print("export per_course status:", resp3.status_code, "bytes:", len(resp3.content))
assert resp3.status_code == 200
with open("/tmp/synctest/api_percourse.zip", "wb") as f:
    f.write(resp3.content)

print("\nOK -- wrote /tmp/synctest/api_merged.ics and /tmp/synctest/api_percourse.zip")
