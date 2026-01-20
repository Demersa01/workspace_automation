import os
from dotenv import load_dotenv
from notion_client import Client

import os
from dotenv import load_dotenv
from notion_client import Client

# 1) Load environment variables
load_dotenv()

NOTION_TOKEN = os.getenv("NOTION_TOKEN")
DATABASE_ID = os.getenv("NOTION_DATABASE_ID")
DATA_SOURCE_ID = os.getenv("NOTION_DATA_SOURCE_ID")

if not NOTION_TOKEN or not DATABASE_ID:
    raise SystemExit("Missing NOTION_TOKEN or NOTION_DATABASE_ID in .env")

# 2) Create Notion client
notion = Client(auth=NOTION_TOKEN)

# 3) Get data_source_id if not stored yet (run once)
if not DATA_SOURCE_ID:
    db = notion.databases.retrieve(database_id=DATABASE_ID)
    DATA_SOURCE_ID = db["data_sources"][0]["id"]
    print("Found data_source_id:", DATA_SOURCE_ID)

# 4) Query the database (NEW API)
res = notion.data_sources.query(
    data_source_id=DATA_SOURCE_ID,
    page_size=5
)

#test
print("Connected ✅ Showing up to 5 items:")
for page in res["results"]:
    title_prop = page["properties"].get("Name", {})
    title = ""

    if title_prop.get("type") == "title" and title_prop.get("title"):
        title = title_prop["title"][0]["plain_text"]

    print("-", title or "(no title)")