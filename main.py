"""
main.py

CLI entrypoint.

Commands:
- python main.py canvas  -> Canvas → Notion (upsert by Canvas ID)
- python main.py google  -> Notion → Google Calendar (upsert by Google Event ID)
- python main.py all     -> canvas then google
"""

from __future__ import annotations

import sys

from canvas import CanvasClient, pull_canvas_items
from notion_client import NotionMasterClient, load_notion_config
from save_to_google import sync_notion_to_google_calendar
from utils import (
    compute_date_window,
    env_bool,
    env_int,
    env_str,
    load_env,
    require_env,
    setup_logger,
)


def sync_canvas_to_notion() -> dict:
    debug = env_bool("DEBUG", False)
    logger = setup_logger(debug=debug)

    base_url = require_env("CANVAS_BASE_URL")
    token = require_env("CANVAS_API_TOKEN")
    timezone_name = env_str("TIMEZONE", "America/Los_Angeles") or "America/Los_Angeles"
    include_past_days = env_int("INCLUDE_PAST_DAYS", 14)
    lookahead_days = env_int("SYNC_LOOKAHEAD_DAYS", 120)

    window = compute_date_window(
        tz_name=timezone_name,
        include_past_days=include_past_days,
        lookahead_days=lookahead_days,
    )

    cfg = load_notion_config()
    notion = NotionMasterClient(cfg)

    client = CanvasClient(base_url=base_url, api_token=token)
    items, restricted_courses = pull_canvas_items(client=client, window=window, logger=logger)

    created = updated = errors = 0
    for item in items:
        try:
            action, _page_id = notion.upsert_canvas_item(item)
            if action == "created":
                created += 1
            else:
                updated += 1
        except Exception as e:
            errors += 1
            logger.exception("Error upserting Canvas item %s: %s", item.get("canvas_id"), e)

    if restricted_courses:
        logger.warning("Restricted courses (skipped): %s", ", ".join(restricted_courses))

    logger.info("Canvas → Notion done. created=%d updated=%d errors=%d", created, updated, errors)
    return {"created": created, "updated": updated, "errors": errors, "restricted": len(restricted_courses)}


def main(argv: list[str]) -> int:
    load_env()

    cmd = argv[1] if len(argv) > 1 else "all"
    if cmd not in {"canvas", "google", "all"}:
        print("Usage: python main.py [canvas|google|all]")
        return 2

    if cmd in {"canvas", "all"}:
        sync_canvas_to_notion()

    if cmd in {"google", "all"}:
        sync_notion_to_google_calendar()

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
