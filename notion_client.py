"""
notion_client.py

Notion integration for the Master database (data source).

Important note about naming:
- The PyPI dependency is also named `notion_client`.
- This file is named `notion_client.py` to match your desired structure, but we
  must avoid importing ourselves when we need the external SDK.

We do that by importing the SDK lazily with importlib and referencing
`notion_client.Client` from the installed package.
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from utils import env_bool, env_str, require_env


def _sdk_client_class():
    """
    Load the external `notion_client` SDK safely even though this module
    shares its name.
    """
    # This project intentionally has a top-level file named `notion_client.py`,
    # which shadows the PyPI package `notion_client` (installed via notion-client).
    #
    # To reliably import the SDK, we:
    # - temporarily remove this module from sys.modules
    # - temporarily remove the project root (and "") from sys.path
    # - import notion_client.client from site-packages
    project_root = os.path.abspath(os.getcwd())
    original_sys_path = list(sys.path)
    removed_self = sys.modules.pop("notion_client", None)

    try:
        sys.path = [p for p in original_sys_path if os.path.abspath(p or project_root) != project_root and p not in {"", "."}]
        sdk_mod = importlib.import_module("notion_client.client")
        Client = getattr(sdk_mod, "Client", None)
        if Client is None:
            raise ImportError("External 'notion_client.client' did not export Client.")
        return Client
    finally:
        # restore interpreter state
        sys.path = original_sys_path
        if removed_self is not None:
            sys.modules["notion_client"] = removed_self


@dataclass(frozen=True)
class NotionConfig:
    token: str
    data_source_id: str
    database_id: Optional[str]  # Optional: used for creating pages if data_source doesn't work
    dry_run: bool


def load_notion_config() -> NotionConfig:
    token = require_env("NOTION_TOKEN")
    data_source_id = require_env("NOTION_DATA_SOURCE_ID")
    # database_id is required for creating pages (even when using data sources for queries)
    database_id = env_str("NOTION_DATABASE_ID", None)
    if not database_id:
        # Try to get it from data_source if possible, but usually you need to provide it
        # The database_id is in your Notion database URL: notion.so/workspace/DATABASE_ID
        raise ValueError(
            "NOTION_DATABASE_ID is required for creating pages. "
            "Add it to your .env file. You can find it in your Notion database URL."
        )
    dry_run = env_bool("DRY_RUN", False)
    return NotionConfig(token=token, data_source_id=data_source_id, database_id=database_id, dry_run=dry_run)


class NotionMasterClient:
    """
    Wrapper around Notion API calls we use in this project.
    """

    def __init__(self, cfg: NotionConfig):
        Client = _sdk_client_class()
        self.notion = Client(auth=cfg.token)
        self.data_source_id = cfg.data_source_id
        self.database_id = cfg.database_id
        self.dry_run = cfg.dry_run

    # -------------------------
    # Query helpers (pagination)
    # -------------------------
    def query_all(self, *, filter_obj: Optional[dict] = None, sorts: Optional[list] = None) -> List[dict]:
        results: List[dict] = []
        start_cursor = None

        while True:
            payload: Dict[str, Any] = {"data_source_id": self.data_source_id, "page_size": 100}
            if filter_obj:
                payload["filter"] = filter_obj
            if sorts:
                payload["sorts"] = sorts
            if start_cursor:
                payload["start_cursor"] = start_cursor

            resp = self.notion.data_sources.query(**payload)
            results.extend(resp.get("results", []))

            if not resp.get("has_more"):
                break
            start_cursor = resp.get("next_cursor")

        return results

    def page_exists(self, *, page_id: str) -> bool:
        """
        Return True if a page can be retrieved and is not archived/trashed.

        Note: In Notion UI, "delete" usually means "move to trash" (or archive),
        and the API can still retrieve the page. For calendar cleanup purposes,
        we treat archived/trashed pages as deleted.
        """
        try:
            page = self.notion.pages.retrieve(page_id=page_id)
            if page.get("archived") is True:
                return False
            if page.get("in_trash") is True:
                return False
            return True
        except Exception:
            return False

    # -------------------------
    # Property read helpers
    # -------------------------
    @staticmethod
    def _props(page: dict) -> dict:
        return page.get("properties", {}) or {}

    @staticmethod
    def read_title(props: dict, name: str) -> str:
        p = props.get(name) or {}
        if p.get("type") != "title":
            return ""
        arr = p.get("title") or []
        return arr[0].get("plain_text", "") if arr else ""

    @staticmethod
    def read_rich_text(props: dict, name: str) -> str:
        p = props.get(name) or {}
        if p.get("type") != "rich_text":
            return ""
        arr = p.get("rich_text") or []
        return arr[0].get("plain_text", "") if arr else ""

    @staticmethod
    def read_select(props: dict, name: str) -> Optional[str]:
        p = props.get(name) or {}
        if p.get("type") != "select":
            return None
        sel = p.get("select")
        return sel.get("name") if sel else None

    @staticmethod
    def read_status(props: dict, name: str) -> Optional[str]:
        p = props.get(name) or {}
        if p.get("type") != "status":
            return None
        st = p.get("status")
        return st.get("name") if st else None

    @staticmethod
    def read_date_start(props: dict, name: str) -> Optional[str]:
        p = props.get(name) or {}
        if p.get("type") != "date":
            return None
        d = p.get("date")
        return d.get("start") if d else None

    # -------------------------
    # Upsert by Canvas ID
    # -------------------------
    def find_canvas_page(self, *, canvas_id: str) -> Optional[dict]:
        """
        Find a page by Canvas ID (for deduplication).
        Uses only Canvas ID since that's the unique identifier.
        """
        filter_obj = {
            "property": "Canvas ID",
            "rich_text": {"equals": canvas_id}
        }
        results = self.query_all(filter_obj=filter_obj)
        return results[0] if results else None

    @staticmethod
    def canvas_item_to_properties(item: dict) -> dict:
        """
        Map a normalized Canvas item into the required Notion properties.
        Assumes your Notion database has the exact property names from the spec.
        """
        # Truncate description to Notion's 2000 character limit
        description = item.get("description", "")
        if len(description) > 2000:
            description = description[:1997] + "..."
        
        props: Dict[str, Any] = {
            "Name": {"title": [{"text": {"content": item.get("name", "")}}]},
            "Type": {"select": {"name": item.get("type", "Assignment")}},
            "Area": {"select": {"name": item.get("area", "School")}},
            "Description": {"rich_text": [{"text": {"content": description}}]},
            "Canvas ID": {"rich_text": [{"text": {"content": item.get("canvas_id", "")}}]},
        }
        
        # Canvas Course ID is optional (only set if your database has this property)
        # Uncomment if your Notion database has a "Canvas Course ID" property:
        # props["Canvas Course ID"] = {"rich_text": [{"text": {"content": item.get("canvas_course_id", "")}}]}
        
        # Due date (only if provided)
        if item.get("due"):
            props["Due"] = {"date": {"start": item.get("due")}}
        
        # Source property (optional - only set if your database has it)
        # Uncomment if your Notion database has a "Source" property:
        # props["Source"] = {"select": {"name": "Canvas"}}

        class_label = item.get("class_label") or "Unknown"
        props["Class"] = {"select": {"name": class_label}}

        # Only default Status for assignments; events can still be Not Started if your DB requires Status.
        if item.get("type") == "Assignment":
            props["Status"] = {"status": {"name": "Not Started"}}
        else:
            props["Status"] = {"status": {"name": "Not Started"}}

        return props

    def upsert_canvas_item(self, item: dict) -> Tuple[str, str]:
        """
        Upsert a Canvas item into Notion.
        Returns: (action, page_id) where action is "created" or "updated".
        """
        canvas_id = str(item.get("canvas_id", "")).strip()
        if not canvas_id:
            raise ValueError("Canvas item missing canvas_id")

        existing = self.find_canvas_page(canvas_id=canvas_id)
        props = self.canvas_item_to_properties(item)

        if existing:
            page_id = existing["id"]
            if not self.dry_run:
                self.notion.pages.update(page_id=page_id, properties=props)
            return "updated", page_id

        if not self.dry_run:
            # Use database_id for page creation (required by Notion API)
            parent = {"database_id": self.database_id}
            
            created = self.notion.pages.create(
                parent=parent,
                properties=props,
            )
            return "created", created["id"]

        # dry-run: fake a page id
        return "created", "dry_run"

    # -------------------------
    # General updates (e.g., save Google Event ID)
    # -------------------------
    def set_google_event_id(self, *, page_id: str, google_event_id: str) -> None:
        props = {"Google Event ID": {"rich_text": [{"text": {"content": google_event_id}}]}}
        if not self.dry_run:
            self.notion.pages.update(page_id=page_id, properties=props)

