"""
google_calendar.py

Google Calendar OAuth + event operations.

Stores OAuth token in token.json and reads credentials.json from project root.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build


SCOPES = ["https://www.googleapis.com/auth/calendar"]


TYPE_COLOR_ID = {
    "Assignment": "11",  # red
    "To-Do": "10",       # green
    "Event": "3",        # purple
    "Personal": "9",     # blue (for Personal area items)
}


def get_calendar_service(
    *,
    credentials_path: str = "credentials.json",
    token_path: str = "token.json",
) -> Any:
    """
    Create an authenticated Google Calendar service client.
    """
    creds: Optional[Credentials] = None

    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(credentials_path, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())

    return build("calendar", "v3", credentials=creds)


def create_event(service: Any, *, calendar_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return service.events().insert(calendarId=calendar_id, body=payload).execute()


def update_event(service: Any, *, calendar_id: str, event_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return service.events().update(calendarId=calendar_id, eventId=event_id, body=payload).execute()


def delete_event(service: Any, *, calendar_id: str, event_id: str) -> None:
    service.events().delete(calendarId=calendar_id, eventId=event_id).execute()


def type_to_color_id(item_type: str, area: Optional[str] = None) -> str:
    """
    Map item type and area to Google Calendar color ID.
    
    Color mapping:
    - Assignment: RED (11)
    - Event/Exam: Purple (3)
    - Personal area: Blue (9)
    - To-Do: Green (10)
    - Default: Gray (1)
    """
    # Personal area items get blue color regardless of type
    if area and area.lower() == "personal":
        return TYPE_COLOR_ID.get("Personal", "9")
    
    return TYPE_COLOR_ID.get(item_type, "1")

