# =========================
# PROJECT: Notion Hub + Canvas Import + Google Calendar Sync + Telegram Daily Digest
# =========================

# -----------------------------------------
# 0) SETUP / CONFIG (one-time + always used)
# -----------------------------------------
# REQUIREMENTS:
# - .venv + requirements installed
# - .env contains:
#   NOTION_TOKEN
#   NOTION_DATABASE_ID              # optional after you have data source id
#   NOTION_DATA_SOURCE_ID           # required (you already have this)
#   CANVAS_BASE_URL                 # ex: https://<school>.instructure.com
#   CANVAS_TOKEN
#   GOOGLE_CALENDAR_ID              # later (ex: "primary" or a specific calendar)
#   TELEGRAM_BOT_TOKEN              # later
#   TELEGRAM_CHAT_ID                # later
#
# RULES:
# - Notion is the source of truth
# - One Master Tasks database, everything else = linked views
# - Use IDs to prevent duplicates:
#   Canvas ID (dedupe for imports)
#   Google Event ID (dedupe for calendar sync)


# -----------------------------------------
# 1) NOTION "CONTRACT" (database schema)
# -----------------------------------------
# REQUIRED PROPERTIES (must match names exactly in Notion):
# - Name (title)
# - Area (select): School | Personal
# - Type (select): Assignment | Task | Event | Exam | Goal
# - Due (date)  # ISO datetime
# - Status (select): Not started | In progress | Done
# - Sync to Calendar (checkbox)
# - Color Label (select): Red | Blue | Green | Yellow | Purple (your choice)
# - Canvas ID (rich_text)
# - Google Event ID (rich_text)
# - URL (url)
#
# OPTIONAL BUT USEFUL:
# - Course (select)
# - Priority (select): Low | Medium | High
# - Estimated Time (number)


# -----------------------------------------
# 2) MODULE: notion_api.py (core read/write)
# -----------------------------------------
# PURPOSE:
# - All Notion API interactions live here (single place)
#
# NEEDS:
# - load_dotenv() then read env vars
# - notion = Client(auth=NOTION_TOKEN)
#
# FUNCTIONS YOU BUILD:
#
# def notion_query(filter: dict | None, sorts: list | None, page_size: int, start_cursor: str | None) -> dict:
#     # calls notion.data_sources.query(data_source_id=NOTION_DATA_SOURCE_ID, ...)
#     # returns raw Notion JSON response (results + pagination)
#
# def notion_list_rows(limit: int) -> list[dict]:
#     # returns list of raw row objects
#
# def notion_create_row(properties: dict) -> str:
#     # calls notion.pages.create(parent={"data_source":{"id":NOTION_DATA_SOURCE_ID}}, properties=properties)
#     # returns new page_id
#
# def notion_update_row(page_id: str, properties: dict) -> None:
#     # calls notion.pages.update(page_id=page_id, properties=properties)
#
# PROPERTY READ HELPERS (safe parsers):
# def read_title(props, "Name") -> str
# def read_select(props, "Area") -> str | None
# def read_checkbox(props, "Sync to Calendar") -> bool
# def read_date_start(props, "Due") -> str | None
# def read_rich_text(props, "Canvas ID") -> str | None
# def read_url(props, "URL") -> str | None


# -----------------------------------------
# 3) CANONICAL INTERNAL MODEL (standard dict)
# -----------------------------------------
# PURPOSE:
# - Normalize Notion / Canvas / Calendar into one consistent shape
#
# def to_task_model(notion_row: dict) -> dict:
#     # returns:
#     # {
#     #   "page_id": "...",
#     #   "name": "...",
#     #   "area": "School|Personal",
#     #   "type": "Assignment|Task|Event|Exam|Goal",
#     #   "due": "ISO datetime|None",
#     #   "status": "...",
#     #   "sync": True/False,
#     #   "color": "Red|Blue|...",
#     #   "canvas_id": "str|None",
#     #   "google_event_id": "str|None",
#     #   "url": "str|None",
#     #   "course": "str|None",
#     #   "priority": "Low|Medium|High|None",
#     # }


# -----------------------------------------
# 4) MODULE: canvas_api.py (read assignments)
# -----------------------------------------
# PURPOSE:
# - Pull courses + assignments from Canvas
#
# NEEDS:
# - CANVAS_BASE_URL
# - CANVAS_TOKEN (Authorization: Bearer ...)
#
# FUNCTIONS YOU BUILD:
#
# def canvas_get_courses() -> list[dict]:
#     # GET /api/v1/courses?enrollment_state=active
#     # returns list of {id, name, ...}
#
# def canvas_get_assignments(course_id: str) -> list[dict]:
#     # GET /api/v1/courses/{course_id}/assignments
#     # returns list of assignments
#
# def canvas_normalize_assignment(course: dict, assignment: dict) -> dict:
#     # produce "task-like" dict:
#     # {
#     #   "name": f"{course_name} - {assignment_name}",
#     #   "area": "School",
#     #   "type": "Assignment",
#     #   "due": assignment["due_at"] (ISO) or None,
#     #   "status": "Not started" (default),
#     #   "sync": True (default),
#     #   "color": (mapped by course or default),
#     #   "canvas_id": str(assignment["id"]),
#     #   "url": assignment["html_url"] or similar,
#     #   "course": course_name,
#     # }


# ---------------------------------------------------------
# 5) MODULE: notion_upsert.py (Canvas -> Notion)
# ---------------------------------------------------------
# PURPOSE:
# - Upsert Canvas assignments into Notion without duplicates
#
# KEY IDEA:
# - Canvas ID is the unique key
#
# FUNCTIONS YOU BUILD:
#
# def notion_find_by_canvas_id(canvas_id: str) -> dict | None:
#     # Notion query filter:
#     # property "Canvas ID" rich_text equals canvas_id
#     # return first match or None
#
# def notion_upsert_canvas_assignment(task_like: dict) -> str:
#     # if found -> update due/name/url/course (Canvas-owned fields)
#     # else -> create a new row with defaults
#     # returns notion page_id
#
# UPDATE POLICY (important):
# - Only overwrite fields that belong to Canvas:
#   Name, Due, URL, Course, Canvas ID
# - Do NOT overwrite your manual fields:
#   Priority, Status (unless empty), Color Label, Sync to Calendar (unless you want default)


# ---------------------------------------------------------
# 6) MODULE: google_calendar_sync.py (Notion -> Calendar)
# ---------------------------------------------------------
# PURPOSE:
# - Create/update Google Calendar events from Notion tasks
#
# NEEDS:
# - Google Calendar credentials + calendar id
# - mapping from Notion Color Label -> Google event colorId
#
# FUNCTIONS YOU BUILD:
#
# def get_sync_queue_from_notion() -> list[dict]:
#     # Notion query filter:
#     # Sync to Calendar == True
#     # Status != Done
#     # Due is not empty
#     # return list of task models
#
# def calendar_create_event(task: dict) -> str:
#     # create event in Google Calendar:
#     # - title = task["name"]
#     # - start/end = based on due
#     # - description = include Notion URL + Canvas URL if present
#     # - colorId = map(task["color"])
#     # return google_event_id
#
# def calendar_update_event(task: dict) -> None:
#     # update existing event (google_event_id exists)
#     # keep it in sync with Notion changes (due/title/color)
#
# def calendar_sync_one(task: dict) -> None:
#     # if task["google_event_id"] exists -> update
#     # else -> create then write back Google Event ID to Notion row
#
# def calendar_sync_all() -> None:
#     # loop over sync queue and sync each
#
# IMPORTANT:
# - Never create duplicates: always store Google Event ID back into Notion


# ---------------------------------------------------------
# 7) MODULE: Poke AI  (Daily Summary)
# ---------------------------------------------------------
# PURPOSE:
# - Send a daily message with:
#   - due today
#   - overdue
#   - upcoming (next 3-5)
#   - goals/habits summary (if you track them)
#

#
# FUNCTIONS YOU BUILD:
#
# def notion_get_due_today() -> list[dict]:
#     # query tasks where Due is today (local timezone)
#
# def notion_get_overdue() -> list[dict]:
#     # Due < now AND Status != Done
#
# def notion_get_upcoming(days: int = 7) -> list[dict]:
#     # Due within next N days
#



# ---------------------------------------------------------
# 8) RUNNERS (entrypoints / commands)
# ---------------------------------------------------------
# PURPOSE:
# - small scripts you can run independently
#
# python run_canvas_import.py
#   -> imports assignments into Notion (upsert)
#
# python run_calendar_sync.py
#   -> sync Notion items (Sync to Calendar ✅) to Google Calendar
#
# python run_daily_digest.py
#   -> send Telegram digest
#
# python run_all.py
#   -> canvas import -> calendar sync -> (optional) digest
#
# WHY:
# - easier debugging
# - easier scheduling (cron jobs)


# ---------------------------------------------------------
# 9) SCHEDULING (automation without a server)
# ---------------------------------------------------------
# OPTIONS:
# - macOS cron/launchd:
#   - run_canvas_import every 6 hours
#   - run_calendar_sync every 1-3 hours
#   - run_daily_digest once per day (ex 7am)
#
# LATER OPTIONS:
# - GitHub Actions schedule
# - Render cron job
# - tiny VPS
#
# IMPORTANT:
# - schedules should be slow/steady (no need for real-time)


# ---------------------------------------------------------
# 10) SAFETY + QUALITY (must-have)
# ---------------------------------------------------------
# - Logging:
#   - log what you create/update
#   - keep a debug mode
#
# - Error handling:
#   - if Canvas fails, don’t break Calendar sync
#   - if Calendar fails for one task, continue others
#
# - Idempotency:
#   - Canvas import must not create duplicates (Canvas ID)
#   - Calendar sync must not create duplicates (Google Event ID)
#
# - Timezone correctness:
#   - always interpret "Due today" in your local timezone
#   - store ISO strings consistently
#
# - Don’t overwrite manual Notion fields:
#   - priority, status, color, sync flag are user-controlled


# =========================
# RECOMMENDED BUILD ORDER
# =========================
# 1) Notion read/write stable (DONE)
# 2) Upsert logic by Canvas ID (Notion-only test first)
# 3) Canvas -> Notion importer
# 4) Notion -> Google Calendar sync (create/update + color map)
# 6) Scheduling jobs