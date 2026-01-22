"""
canvas.py

Canvas API integration.

Responsibilities:
- Fetch courses (best-effort labels, detect restricted courses)
- Fetch assignments per course (paginated)
- Normalize assignments into a consistent dict that can be upserted into Notion
- Filter items by a configurable date window
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import requests

from utils import DateWindow, in_window, parse_iso_datetime, strip_html_to_text


EXAM_KEYWORDS = ("exam", "midterm", "final", "quiz", "test")


@dataclass(frozen=True)
class CourseInfo:
    label: str
    restricted: bool


class CanvasClient:
    def __init__(self, *, base_url: str, api_token: str, timeout_s: int = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {api_token}"})
        self.timeout_s = timeout_s

    def get(self, endpoint: str, params: Optional[dict] = None) -> requests.Response:
        url = f"{self.base_url}{endpoint}"
        return self.session.get(url, params=params or {}, timeout=self.timeout_s)

    def get_paginated(self, endpoint: str, params: Optional[dict] = None) -> List[dict]:
        """
        Fetch all pages following RFC5988 Link headers used by Canvas.
        """
        results: List[dict] = []
        url = f"{self.base_url}{endpoint}"
        params = params or {}

        while True:
            resp = self.session.get(url, params=params, timeout=self.timeout_s)
            resp.raise_for_status()
            chunk = resp.json()
            if isinstance(chunk, list):
                results.extend(chunk)
            else:
                # Defensive: Canvas endpoints here should return lists
                break

            next_url = resp.links.get("next", {}).get("url")
            if not next_url:
                break
            url = next_url
            params = {}  # next_url already has query params

        return results


def fetch_courses(client: CanvasClient) -> List[dict]:
    return client.get_paginated(
        "/api/v1/courses",
        params={"enrollment_state": "all", "per_page": 100},
    )


def fetch_course_details(client: CanvasClient, course_id: str) -> Optional[dict]:
    """
    Best-effort; some courses may be restricted and return limited fields.
    """
    resp = client.get(
        f"/api/v1/courses/{course_id}",
        params={"include[]": ["term", "teachers"]},
    )
    if resp.status_code >= 400:
        return None
    return resp.json()


def build_course_map(
    client: CanvasClient, courses: List[dict]
) -> Tuple[Dict[str, CourseInfo], List[str]]:
    course_map: Dict[str, CourseInfo] = {}
    restricted: List[str] = []

    for course in courses:
        course_id = str(course.get("id"))

        # Canvas sometimes returns only id + access_restricted_by_date
        access_restricted = bool(course.get("access_restricted_by_date"))

        details = fetch_course_details(client, course_id)
        name = None
        if details and isinstance(details, dict):
            name = details.get("name") or details.get("course_code")
            access_restricted = access_restricted or bool(details.get("access_restricted_by_date"))

        label = name if name else f"Course {course_id}"
        is_restricted = access_restricted or (name is None)

        course_map[course_id] = CourseInfo(label=label, restricted=is_restricted)
        if is_restricted:
            restricted.append(course_id)

    return course_map, restricted


def fetch_assignments_for_course(client: CanvasClient, course_id: str) -> List[dict]:
    return client.get_paginated(
        f"/api/v1/courses/{course_id}/assignments",
        params={"per_page": 100},
    )


def detect_item_type(name: str) -> str:
    n = (name or "").lower()
    return "Event" if any(k in n for k in EXAM_KEYWORDS) else "Assignment"


def normalize_assignment(
    *,
    assignment: dict,
    course_id: str,
    course_map: Dict[str, CourseInfo],
) -> Dict[str, Any]:
    """
    Normalize a Canvas assignment into our internal format.
    Captures all relevant Canvas fields for Notion mapping.
    """
    item_type = detect_item_type(assignment.get("name", ""))
    
    # Build enriched description with Canvas metadata
    base_desc = strip_html_to_text(assignment.get("description") or "")
    metadata_parts = []
    
    # Add points if available
    points = assignment.get("points_possible")
    if points is not None and points > 0:
        metadata_parts.append(f"Points: {points}")
    
    # Add submission types
    sub_types = assignment.get("submission_types", [])
    if sub_types:
        metadata_parts.append(f"Submission: {', '.join(sub_types)}")
    
    # Add unlock/lock dates if present
    unlock_at = assignment.get("unlock_at")
    lock_at = assignment.get("lock_at")
    if unlock_at:
        metadata_parts.append(f"Unlocks: {unlock_at}")
    if lock_at:
        metadata_parts.append(f"Locks: {lock_at}")
    
    # Combine description with metadata
    if metadata_parts:
        enriched_desc = base_desc
        if base_desc:
            enriched_desc += "\n\n"
        enriched_desc += "Canvas Details:\n" + "\n".join(metadata_parts)
    else:
        enriched_desc = base_desc

    return {
        "source": "Canvas",
        "canvas_id": str(assignment.get("id", "")),
        "canvas_course_id": str(course_id),
        "class_label": course_map.get(str(course_id), CourseInfo(label=f"Course {course_id}", restricted=True)).label,
        "name": assignment.get("name") or "",
        "description": enriched_desc,
        "due": assignment.get("due_at"),  # ISO string or None
        "type": item_type,  # Assignment | Event
        "area": "School",
        "url": assignment.get("html_url"),
        # Additional Canvas fields for reference (can be added to Notion if needed)
        "points_possible": assignment.get("points_possible"),
        "submission_types": assignment.get("submission_types", []),
    }


def filter_items_by_window(items: List[Dict[str, Any]], window: DateWindow) -> List[Dict[str, Any]]:
    """
    Filter items by date window.
    Items without due dates are INCLUDED (they'll be created in Notion but won't sync to calendar).
    """
    filtered: List[Dict[str, Any]] = []
    for item in items:
        due_iso = item.get("due")
        due_dt = parse_iso_datetime(due_iso) if due_iso else None
        if due_dt is None:
            # Include items without due dates - they'll be in Notion but not in calendar
            filtered.append(item)
        elif in_window(due_dt, window):
            # Include items with due dates within the window
            filtered.append(item)
    return filtered


def pull_canvas_items(
    *,
    client: CanvasClient,
    window: DateWindow,
    logger=None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    High-level helper used by main.py:
    - fetch courses
    - build course map
    - fetch assignments for ALL courses (including restricted - best effort)
    - normalize + window filter
    
    Attempts to fetch assignments even from restricted courses.
    If a course fails, logs and continues with other courses.
    """
    courses = fetch_courses(client)
    course_map, restricted_courses = build_course_map(client, courses)

    all_items: List[Dict[str, Any]] = []

    for course in courses:
        course_id = str(course.get("id"))
        info = course_map.get(course_id)
        is_restricted = info and info.restricted
        
        # Try to fetch assignments even from restricted courses (best effort)
        try:
            assignments = fetch_assignments_for_course(client, course_id)
            for a in assignments:
                all_items.append(normalize_assignment(assignment=a, course_id=course_id, course_map=course_map))
            
            if logger and is_restricted and assignments:
                logger.info(f"Successfully fetched {len(assignments)} assignments from restricted course {course_id} ({info.label})")
        except Exception as e:
            # If fetching fails (e.g., truly restricted), log and continue
            if logger:
                logger.warning(f"Could not fetch assignments from course {course_id} ({info.label if info else 'unknown'}): {e}")
            continue

    return filter_items_by_window(all_items, window), restricted_courses

