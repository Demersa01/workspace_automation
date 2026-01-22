"""
save_to_google.py

Sync items from Notion → Google Calendar.

Dedup strategy:
- Notion property "Google Event ID" stores the Google event.id.
- If present: update; else: create and write back.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from google_calendar import create_event, delete_event, get_calendar_service, type_to_color_id, update_event
from notion_client import NotionMasterClient, load_notion_config
from utils import (
    DateWindow,
    compute_date_window,
    env_bool,
    env_int,
    env_str,
    parse_iso_datetime,
    setup_logger,
)


def _allowed_types(sync_assignments: bool) -> List[str]:
    types = ["To-Do", "Event"]
    if sync_assignments:
        types.append("Assignment")
    return types


def _notion_filter_calendar_candidates(window: DateWindow, allowed_types: List[str]) -> dict:
    """
    Notion filter:
    - Due is not empty
    - Due within window
    - Type in allowed types
    """
    # Notion date filter expects ISO strings.
    start_iso = window.start.isoformat()
    end_iso = window.end.isoformat()

    return {
        "and": [
            {"property": "Due", "date": {"is_not_empty": True}},
            {"property": "Due", "date": {"on_or_after": start_iso}},
            {"property": "Due", "date": {"on_or_before": end_iso}},
            {"property": "Type", "select": {"is_not_empty": True}},
            {"or": [{"property": "Type", "select": {"equals": t}} for t in allowed_types]},
        ]
    }


def _read_rich_text(props: dict, name: str) -> str:
    p = props.get(name) or {}
    if p.get("type") != "rich_text":
        return ""
    arr = p.get("rich_text") or []
    return arr[0].get("plain_text", "") if arr else ""


def _read_title(props: dict, name: str) -> str:
    p = props.get(name) or {}
    if p.get("type") != "title":
        return ""
    arr = p.get("title") or []
    return arr[0].get("plain_text", "") if arr else ""


def _read_select(props: dict, name: str) -> Optional[str]:
    p = props.get(name) or {}
    if p.get("type") != "select":
        return None
    sel = p.get("select")
    return sel.get("name") if sel else None


def _read_status(props: dict, name: str) -> Optional[str]:
    p = props.get(name) or {}
    if p.get("type") != "status":
        return None
    st = p.get("status")
    return st.get("name") if st else None


def _read_date(props: dict, name: str) -> Optional[dict]:
    p = props.get(name) or {}
    if p.get("type") != "date":
        return None
    return p.get("date")


def _duration_minutes(item_type: str) -> int:
    if item_type == "To-Do":
        return 30
    if item_type == "Assignment":
        return 60
    if item_type == "Event":
        return 120
    return 60


def _build_event_times(*, due: dict, timezone_name: str, item_type: str) -> Dict[str, Any]:
    """
    Convert Notion due property to Google event start/end.

    - If due.start is date-only: all-day event
    - If due.start includes time: timed event, with default duration if end is missing
    """
    start = due.get("start")
    end = due.get("end")
    if not start:
        raise ValueError("Missing due.start")

    # Date-only start is 10 chars: YYYY-MM-DD
    if len(start) == 10:
        # All-day events in Google Calendar use exclusive end date.
        end_date = end if end and len(end) == 10 else start
        if end_date == start:
            # exclusive end should be next day
            start_dt = parse_iso_datetime(start)
            if start_dt is None:
                raise ValueError(f"Could not parse date-only start: {start}")
            end_date = (start_dt + timedelta(days=1)).date().isoformat()

        return {"start": {"date": start}, "end": {"date": end_date}}

    # Timed event
    start_dt = parse_iso_datetime(start)
    if start_dt is None:
        raise ValueError(f"Could not parse due.start: {start}")

    if end:
        end_dt = parse_iso_datetime(end)
        if end_dt is None:
            end_dt = start_dt + timedelta(minutes=_duration_minutes(item_type))
    else:
        end_dt = start_dt + timedelta(minutes=_duration_minutes(item_type))

    return {
        "start": {"dateTime": start_dt.isoformat(), "timeZone": timezone_name},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": timezone_name},
    }


def _build_event_payload(page: dict, *, timezone_name: str) -> Optional[Dict[str, Any]]:
    props = page.get("properties", {}) or {}

    name = _read_title(props, "Name")
    item_type = _read_select(props, "Type") or ""
    area = _read_select(props, "Area") or ""
    class_name = _read_select(props, "Class") or ""
    description = _read_rich_text(props, "Description")
    due = _read_date(props, "Due")
    if not due or not due.get("start"):
        return None

    # Calendar title format
    prefix = f"[{item_type}]"
    if area:
        prefix += f" {area}"
    if class_name and item_type == "Assignment":
        prefix += f" {class_name}"
    summary = f"{prefix} - {name}"

    times = _build_event_times(due=due, timezone_name=timezone_name, item_type=item_type)

    lines = []
    if class_name:
        lines.append(f"Class: {class_name}")
    if area:
        lines.append(f"Area: {area}")
    if description:
        lines.append("")
        lines.append(description)
    lines.append("")
    lines.append(f"Notion: {page.get('url', '')}")
    payload: Dict[str, Any] = {
        "summary": summary,
        "description": "\n".join([l for l in lines if l is not None]),
        "colorId": type_to_color_id(item_type, area=area),
        **times,
    }
    # Tag events so we can later delete them if the Notion page is deleted.
    payload["extendedProperties"] = {
        "private": {
            "notion_page_id": page.get("id", ""),
        }
    }
    return payload


def _list_events_in_window(service: Any, *, calendar_id: str, window: DateWindow) -> List[dict]:
    """
    List Google Calendar events within the sync window.
    We use this for cleanup of events tied to deleted Notion pages.
    """
    events: List[dict] = []
    page_token: Optional[str] = None

    while True:
        resp = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=window.start.isoformat(),
                timeMax=window.end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                pageToken=page_token,
                maxResults=2500,
            )
            .execute()
        )
        events.extend(resp.get("items", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return events


def _cleanup_deleted_notion_pages(
    *,
    service: Any,
    calendar_id: str,
    notion: NotionMasterClient,
    window: DateWindow,
    alive_page_ids: set,
    dry_run: bool,
    logger,
) -> int:
    """
    Delete calendar events that were created/managed by this tool if their Notion
    page was deleted.

    Safety:
    - Only affects events in the current window.
    - Only affects events that have our private extendedProperties.notion_page_id.
    """
    deleted = 0
    events = _list_events_in_window(service, calendar_id=calendar_id, window=window)

    for ev in events:
        notion_page_id = (
            (ev.get("extendedProperties") or {})
            .get("private", {})
            .get("notion_page_id")
        )
        if not notion_page_id:
            continue  # not managed by us

        # If it wasn't returned by our query, it might be outside filters OR deleted.
        if notion_page_id in alive_page_ids:
            continue

        # Confirm deletion/inaccessibility with a retrieve call.
        if notion.page_exists(page_id=notion_page_id):
            continue

        event_id = ev.get("id")
        if not event_id:
            continue

        if dry_run:
            logger.info("DRY_RUN would delete calendar event %s (Notion page deleted: %s)", event_id, notion_page_id)
        else:
            delete_event(service, calendar_id=calendar_id, event_id=event_id)
            logger.info("Deleted calendar event %s (Notion page deleted: %s)", event_id, notion_page_id)
        deleted += 1

    return deleted


def sync_notion_to_google_calendar() -> Dict[str, int]:
    """
    Main sync routine. Returns counters.
    """
    debug = env_bool("DEBUG", False)
    logger = setup_logger(debug=debug)

    timezone_name = env_str("TIMEZONE", "America/Los_Angeles") or "America/Los_Angeles"
    calendar_id = env_str("GOOGLE_CALENDAR_ID", "primary") or "primary"
    include_past_days = env_int("INCLUDE_PAST_DAYS", 14)
    lookahead_days = env_int("SYNC_LOOKAHEAD_DAYS", 120)
    sync_assignments = env_bool("SYNC_ASSIGNMENTS_TO_CALENDAR", True)  # Default: sync assignments
    delete_if_notion_deleted = env_bool("DELETE_CALENDAR_EVENT_IF_NOTION_DELETED", False)

    cfg = load_notion_config()
    notion = NotionMasterClient(cfg)

    window = compute_date_window(
        tz_name=timezone_name,
        include_past_days=include_past_days,
        lookahead_days=lookahead_days,
    )
    allowed = _allowed_types(sync_assignments)

    logger.info("Notion → Google sync start (dry_run=%s)", cfg.dry_run)
    logger.info("Window: %s .. %s", window.start.isoformat(), window.end.isoformat())
    logger.info("Allowed Types: %s", ", ".join(allowed))

    service = get_calendar_service()

    pages = notion.query_all(filter_obj=_notion_filter_calendar_candidates(window, allowed))
    alive_page_ids = {p.get("id") for p in pages if p.get("id")}

    created = updated = skipped = errors = 0

    for page in pages:
        try:
            props = page.get("properties", {}) or {}
            item_type = _read_select(props, "Type") or ""
            status = _read_status(props, "Status") or ""
            if item_type == "Assignment" and not sync_assignments:
                skipped += 1
                continue

            # Optional policy: skip Done items (simple, safe)
            if status == "Done":
                skipped += 1
                continue

            payload = _build_event_payload(page, timezone_name=timezone_name)
            if payload is None:
                skipped += 1
                continue

            google_event_id = _read_rich_text(props, "Google Event ID").strip()

            if google_event_id:
                if cfg.dry_run:
                    logger.info("DRY_RUN would update event %s for page %s", google_event_id, page.get("id"))
                else:
                    update_event(service, calendar_id=calendar_id, event_id=google_event_id, payload=payload)
                updated += 1
            else:
                if cfg.dry_run:
                    logger.info("DRY_RUN would create event for page %s", page.get("id"))
                    created += 1
                else:
                    created_event = create_event(service, calendar_id=calendar_id, payload=payload)
                    new_id = created_event.get("id")
                    if new_id:
                        notion.set_google_event_id(page_id=page["id"], google_event_id=new_id)
                    created += 1

        except Exception as e:
            errors += 1
            logger.exception("Error syncing page %s: %s", page.get("id"), e)

    deleted = 0
    if delete_if_notion_deleted:
        deleted = _cleanup_deleted_notion_pages(
            service=service,
            calendar_id=calendar_id,
            notion=notion,
            window=window,
            alive_page_ids=alive_page_ids,
            dry_run=cfg.dry_run,
            logger=logger,
        )

    logger.info(
        "Notion → Google sync done. created=%d updated=%d skipped=%d deleted=%d errors=%d",
        created,
        updated,
        skipped,
        deleted,
        errors,
    )
    return {"created": created, "updated": updated, "skipped": skipped, "deleted": deleted, "errors": errors}


if __name__ == "__main__":
    sync_notion_to_google_calendar()