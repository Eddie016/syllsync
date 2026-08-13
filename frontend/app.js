// SyllSync frontend. No build step, no frameworks.
//
// The API key is saved to localStorage on THIS DEVICE only, so you don't
// have to re-paste it every reload -- it's still never sent anywhere but
// Anthropic's API, and never touches our server/database at all. Use the
// "Forget saved key" link to clear it.

const state = {
  apiKey: "",
  files: [], // staged File objects, built up across possibly several picks -- see file-input handling below
  syllabi: [], // mirrors the ParsedSyllabus[] JSON from /api/parse
};

const API_KEY_STORAGE_KEY = "syllsync_api_key";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

// --- API key persistence (localStorage, this device only) ------------------
(function restoreApiKey() {
  const saved = localStorage.getItem(API_KEY_STORAGE_KEY);
  if (saved) $("#api-key").value = saved;
})();

$("#api-key").addEventListener("input", (e) => {
  const v = e.target.value.trim();
  if (v) localStorage.setItem(API_KEY_STORAGE_KEY, v);
  else localStorage.removeItem(API_KEY_STORAGE_KEY);
});

$("#forget-key-link").addEventListener("click", (e) => {
  e.preventDefault();
  localStorage.removeItem(API_KEY_STORAGE_KEY);
  $("#api-key").value = "";
});

// --- file staging (add across multiple picks, remove individually) --------
// A plain <input type=file> replaces its whole FileList on every pick, which
// is why selecting once then selecting again used to wipe out the first
// batch. Instead we ADD whatever's newly picked into state.files, reset the
// input so the same file can be re-picked later if removed, and render the
// running list with a per-file remove button -- state.files (not the input
// element) is what actually gets uploaded.
function fileKey(f) {
  return `${f.name}::${f.size}::${f.lastModified}`;
}

function addFiles(fileList) {
  const existing = new Set(state.files.map(fileKey));
  for (const f of fileList) {
    const key = fileKey(f);
    if (existing.has(key)) continue; // skip exact duplicate (same name/size/mtime)
    existing.add(key);
    state.files.push(f);
  }
  renderFileList();
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function renderFileList() {
  const listEl = $("#file-list");
  listEl.innerHTML = "";
  state.files.forEach((f, i) => {
    const li = document.createElement("li");

    const name = document.createElement("span");
    name.className = "file-name";
    name.textContent = f.name;
    name.title = f.name;

    const size = document.createElement("span");
    size.className = "file-size";
    size.textContent = formatBytes(f.size);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "file-remove";
    remove.textContent = "✕";
    remove.title = "Remove this file";
    remove.addEventListener("click", () => {
      state.files.splice(i, 1);
      renderFileList();
    });

    li.append(name, size, remove);
    listEl.appendChild(li);
  });
}

$("#file-input").addEventListener("change", (e) => {
  addFiles(e.target.files);
  e.target.value = ""; // clear so picking the same file again still fires 'change'
});

// --- time/date <-> HTML input helpers -------------------------------------
// Pydantic serializes time as "HH:MM:SS"; <input type=time> wants "HH:MM".
const timeToInput = (t) => (t ? t.slice(0, 5) : "");
const inputToTime = (v) => (v ? `${v}:00` : null);
const dateToInput = (d) => d || "";
const inputToDate = (v) => v || null;

// --- process ---------------------------------------------------------------
$("#process-btn").addEventListener("click", async () => {
  const apiKey = $("#api-key").value.trim();
  const termStart = $("#term-start").value;
  const termEnd = $("#term-end").value;
  const files = state.files;
  const errorEl = $("#setup-error");
  errorEl.textContent = "";

  if (!apiKey) return (errorEl.textContent = "Enter your Anthropic API key.");
  // Both dates are optional here -- if left blank, term_start defaults to
  // the document's own stated date or today, and term_end defaults to the
  // document's own stated date or the course's Final Exam date. Both show
  // up editable per-course in the review screen either way.
  if (!files.length) return (errorEl.textContent = "Add at least one syllabus PDF.");

  state.apiKey = apiKey;

  const form = new FormData();
  for (const f of files) form.append("files", f);
  form.append("api_key", apiKey);
  form.append("term_start", termStart);
  form.append("term_end", termEnd);

  $("#setup-panel").classList.add("hidden");
  $("#loading-panel").classList.remove("hidden");

  try {
    const res = await fetch("/api/parse", { method: "POST", body: form });
    const body = await res.json();
    if (!res.ok) throw new Error(body.detail || "Failed to parse syllabi.");

    state.syllabi = body.syllabi;
    renderResults(body.issues);
    populateBatchFields(); // seed the "apply to all" bar from the first course, once
    $("#loading-panel").classList.add("hidden");
    $("#results-panel").classList.remove("hidden");
  } catch (err) {
    $("#loading-panel").classList.add("hidden");
    $("#setup-panel").classList.remove("hidden");
    errorEl.textContent = String(err.message || err);
  }
});

// --- render ------------------------------------------------------------
function renderResults(globalIssues) {
  const globalEl = $("#global-issues");
  globalEl.innerHTML = "";

  const coursesEl = $("#courses");
  coursesEl.innerHTML = "";

  state.syllabi.forEach((syllabus, idx) => {
    coursesEl.appendChild(renderCourseCard(syllabus, idx, globalIssues));
  });
}

function issuesForCourse(courseName, issues) {
  return issues.filter((i) => i.course === courseName);
}

// --- "apply to all courses" batch bar --------------------------------
// One semester's courses almost always share the same timezone and term
// dates -- this lets the user set them once instead of repeating the same
// edit on every course card. Seeded once from the first course right after
// parsing (not re-seeded on every re-render) so it doesn't clobber whatever
// the user is mid-typing into it.
function populateBatchFields() {
  const first = state.syllabi[0];
  if (!first) return;
  $("#batch-timezone").value = first.course.timezone || "";
  $("#batch-term-start").value = dateToInput(first.course.term_start);
  $("#batch-term-end").value = dateToInput(first.course.term_end);
}

$("#batch-apply-btn").addEventListener("click", async () => {
  const tz = $("#batch-timezone").value.trim();
  const ts = $("#batch-term-start").value;
  const te = $("#batch-term-end").value;

  // Blank field = "leave this one alone on every course" rather than
  // "clear it everywhere", so the bar can be used for just timezone, just
  // dates, or all three without accidentally wiping the others.
  state.syllabi.forEach((s) => {
    if (tz) s.course.timezone = tz;
    if (ts) s.course.term_start = inputToDate(ts);
    if (te) s.course.term_end = inputToDate(te);
  });

  await revalidate(); // re-renders every course card with the new values + re-checks conflicts/clamps
});

// Re-runs term_guard on the CURRENT edited state (no PDF/LLM work involved,
// just recomputing clamps/conflicts/exception dates) and re-renders, so
// fixing a date's conflict/warning makes it disappear immediately instead
// of only being correct once you get to export. Reuses the exact same
// Python logic /api/export uses, so there's no risk of the live check and
// the actual export disagreeing.
let revalidateInFlight = false;
async function revalidate() {
  if (revalidateInFlight) return;
  revalidateInFlight = true;
  try {
    const res = await fetch("/api/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ syllabi: state.syllabi }),
    });
    if (!res.ok) return; // silently skip -- this is a live-feedback nicety, not critical path
    const body = await res.json();
    state.syllabi = body.syllabi;
    renderResults(body.issues);
  } finally {
    revalidateInFlight = false;
  }
}

function renderCourseCard(syllabus, idx, allIssues) {
  const tpl = $("#course-template");
  const node = tpl.content.cloneNode(true);
  const card = node.querySelector(".course-card");

  card.querySelector(".course-name").textContent =
    syllabus.course.name + (syllabus.course.code ? ` (${syllabus.course.code})` : "");

  const tz = card.querySelector(".f-timezone");
  tz.value = syllabus.course.timezone || "";
  tz.addEventListener("input", () => (state.syllabi[idx].course.timezone = tz.value));

  const ts = card.querySelector(".f-term-start");
  ts.value = dateToInput(syllabus.course.term_start);
  ts.addEventListener("input", () => (state.syllabi[idx].course.term_start = inputToDate(ts.value)));
  ts.addEventListener("change", revalidate); // value committed -> re-check conflicts/clamps live

  const te = card.querySelector(".f-term-end");
  te.value = dateToInput(syllabus.course.term_end);
  te.addEventListener("input", () => (state.syllabi[idx].course.term_end = inputToDate(te.value)));
  te.addEventListener("change", revalidate);

  const issuesEl = card.querySelector(".course-issues");
  issuesForCourse(syllabus.course.name, allIssues).forEach((issue) => {
    const div = document.createElement("div");
    div.className = `issue ${issue.level}`;
    div.textContent = issue.message;
    issuesEl.appendChild(div);
  });

  const recurringList = card.querySelector(".recurring-list");
  if (syllabus.recurring_events.length === 0) {
    recurringList.innerHTML = '<p class="hint">No weekly meeting time found.</p>';
  }
  syllabus.recurring_events.forEach((rec, recIdx) => {
    recurringList.appendChild(renderRecurringRow(rec, idx, recIdx));
  });

  const singleList = card.querySelector(".single-list");
  syllabus.single_events.forEach((ev, evIdx) => {
    singleList.appendChild(renderSingleRow(ev, idx, evIdx));
  });

  const notesEl = card.querySelector(".course-notes");
  if (syllabus.notes && syllabus.notes.length) {
    const ul = document.createElement("ul");
    syllabus.notes.forEach((n) => {
      const li = document.createElement("li");
      li.textContent = n;
      ul.appendChild(li);
    });
    notesEl.appendChild(document.createTextNode("Parser notes:"));
    notesEl.appendChild(ul);
  }

  return node;
}

function renderRecurringRow(rec, courseIdx, recIdx) {
  const tpl = $("#recurring-row-template");
  const node = tpl.content.cloneNode(true);
  const row = node.querySelector(".event-row");

  const title = row.querySelector(".f-title");
  title.value = rec.title || "";
  title.addEventListener("input", () => {
    state.syllabi[courseIdx].recurring_events[recIdx].title = title.value;
  });

  const days = row.querySelector(".f-days");
  days.value = (rec.days_of_week || []).join(",");
  days.addEventListener("input", () => {
    state.syllabi[courseIdx].recurring_events[recIdx].days_of_week = days.value
      .split(",")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
  });

  const start = row.querySelector(".f-start");
  start.value = timeToInput(rec.start_time);
  start.addEventListener("input", () => {
    state.syllabi[courseIdx].recurring_events[recIdx].start_time = inputToTime(start.value);
  });

  const end = row.querySelector(".f-end");
  end.value = timeToInput(rec.end_time);
  end.addEventListener("input", () => {
    state.syllabi[courseIdx].recurring_events[recIdx].end_time = inputToTime(end.value);
  });

  const loc = row.querySelector(".f-location");
  loc.value = rec.location || "";
  loc.addEventListener("input", () => {
    state.syllabi[courseIdx].recurring_events[recIdx].location = loc.value || null;
  });

  const note = row.querySelector(".f-exceptions-note");
  const range = rec.range_start && rec.range_end ? `${rec.range_start} → ${rec.range_end}` : "no range";
  const exCount = (rec.exception_dates || []).length;
  note.textContent = `${range}${exCount ? `, skips ${exCount} date(s)` : ""}`;

  return node;
}

function renderSingleRow(ev, courseIdx, evIdx) {
  const tpl = $("#single-row-template");
  const node = tpl.content.cloneNode(true);
  const row = node.querySelector(".event-row");

  const type = row.querySelector(".f-type");
  type.value = ev.type;
  type.addEventListener("change", () => {
    state.syllabi[courseIdx].single_events[evIdx].type = type.value;
  });

  const title = row.querySelector(".f-title");
  title.value = ev.title || "";
  title.addEventListener("input", () => {
    state.syllabi[courseIdx].single_events[evIdx].title = title.value;
  });

  const date = row.querySelector(".f-date");
  date.value = dateToInput(ev.date);
  date.addEventListener("input", () => {
    state.syllabi[courseIdx].single_events[evIdx].date = inputToDate(date.value);
  });

  const start = row.querySelector(".f-start");
  start.value = timeToInput(ev.start_time);
  start.addEventListener("input", () => {
    state.syllabi[courseIdx].single_events[evIdx].start_time = inputToTime(start.value);
  });

  const end = row.querySelector(".f-end");
  end.value = timeToInput(ev.end_time);
  end.addEventListener("input", () => {
    state.syllabi[courseIdx].single_events[evIdx].end_time = inputToTime(end.value);
  });

  const loc = row.querySelector(".f-location");
  loc.value = ev.location || "";
  loc.addEventListener("input", () => {
    state.syllabi[courseIdx].single_events[evIdx].location = loc.value || null;
  });

  const conf = row.querySelector(".f-confidence");
  conf.textContent = ev.confidence === "low" ? "⚠ low confidence — verify" : "";
  if (ev.confidence === "low") conf.classList.add("confidence-low");
  if (ev.source_snippet) conf.title = ev.source_snippet;

  return node;
}

// --- export ------------------------------------------------------------
$("#export-btn").addEventListener("click", async () => {
  const mode = $("#export-mode").value;
  const errorEl = $("#export-error");
  errorEl.textContent = "";

  try {
    const res = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ syllabi: state.syllabi, mode }),
    });
    if (!res.ok) {
      const body = await res.json();
      const detail = body.detail;
      const msg =
        typeof detail === "string"
          ? detail
          : [detail.message, ...(detail.issues || []).map((i) => `- ${i.course}: ${i.message}`)].join("\n");
      throw new Error(msg);
    }
    const blob = await res.blob();
    const filename = mode === "merged" ? "syllsync.ics" : "syllsync_courses.zip";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (err) {
    errorEl.textContent = String(err.message || err);
  }
});
