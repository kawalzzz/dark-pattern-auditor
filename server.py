import sqlite3
import uuid
from fastapi.responses import FileResponse
from datetime import datetime
from fastapi import FastAPI
from pydantic import BaseModel, Field

from audit_graph import audit_app    # your LangGraph workflow from File 1

# Create the web app
app = FastAPI(title="DarkPattern Auditor")

@app.get("/")
def home():
    return FileResponse("static/index.html")


# Create the database table when the server starts (same table as Step 6)
conn = sqlite3.connect("audits.db")
cursor = conn.cursor()
cursor.execute("""
CREATE TABLE IF NOT EXISTS audit_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id TEXT,
    created_at TEXT,
    category TEXT,
    risk_score INTEGER,
    text TEXT,
    is_dark_pattern INTEGER,
    pattern_name TEXT,
    severity TEXT,
    reason TEXT
)
""")
conn.commit()
conn.close()


# The form the website must send us
class AuditRequest(BaseModel):
    text: str = Field(min_length=3, max_length=3000)    # between 3 and 3000 characters
    category: str = "General"                         


# The endpoint
@app.post("/audit")
def audit(request: AuditRequest):

    # 1. Run the LangGraph workflow
    result = audit_app.invoke({"text": request.text})

    # 2. Make an id and a time for this audit
    audit_id = str(uuid.uuid4())[:8]
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 3. Save every checked line in the database (same code as Step 6)
    conn = sqlite3.connect("audits.db")
    cursor = conn.cursor()
    for item in result["results"]:
        cursor.execute(
            "INSERT INTO audit_items (audit_id, created_at, category, risk_score, text, is_dark_pattern, pattern_name, severity, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                audit_id,
                created_at,
                request.category,
                result["risk_score"],
                item["text"],
                1 if item["is_dark_pattern"] else 0,
                str(item["pattern_name"]),
                item["severity"],
                item["reason"],
            ),
        )
    conn.commit()
    conn.close()

    # 3. Send the answer back to the website
    return {
        "audit_id": audit_id,
        "risk_score": result["risk_score"],
        "flagged_count": result["flagged_count"],
        "summary": result["summary"],
        "results": result["results"],
    }