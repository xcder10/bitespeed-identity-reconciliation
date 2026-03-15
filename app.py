"""
Bitespeed Backend Task: Identity Reconciliation
A web service with /identify endpoint that links customer contacts.
"""

import sqlite3
import json
import os
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone

DB_PATH = os.environ.get("DB_PATH", "bitespeed.db")
PORT = int(os.environ.get("PORT", 3000))


# ---------------------------------------------------------------------------
# Database setup
# ---------------------------------------------------------------------------

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS Contact (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                phoneNumber     TEXT,
                email           TEXT,
                linkedId        INTEGER,
                linkPrecedence  TEXT NOT NULL CHECK(linkPrecedence IN ('primary','secondary')),
                createdAt       TEXT NOT NULL,
                updatedAt       TEXT NOT NULL,
                deletedAt       TEXT,
                FOREIGN KEY (linkedId) REFERENCES Contact(id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_email       ON Contact(email)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_phone       ON Contact(phoneNumber)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_linkedId    ON Contact(linkedId)")
        conn.commit()


# ---------------------------------------------------------------------------
# Core identity reconciliation logic
# ---------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f+00")


def identify(email: str | None, phone: str | None) -> dict:
    """
    Main reconciliation logic:
    1. Find all contacts matching email OR phone.
    2. If none found  → create new primary contact.
    3. If found       → gather entire cluster, merge if needed, create secondary if new info.
    4. Return consolidated contact payload.
    """
    with get_db() as conn:
        # ------------------------------------------------------------------ #
        # Step 1 – find direct matches (non-deleted)
        # ------------------------------------------------------------------ #
        conditions = []
        params: list = []
        if email:
            conditions.append("email = ?")
            params.append(email)
        if phone:
            conditions.append("phoneNumber = ?")
            params.append(phone)

        where = " OR ".join(conditions)
        direct_matches = conn.execute(
            f"SELECT * FROM Contact WHERE ({where}) AND deletedAt IS NULL",
            params
        ).fetchall()

        # ------------------------------------------------------------------ #
        # Step 2 – no matches → brand-new primary contact
        # ------------------------------------------------------------------ #
        if not direct_matches:
            ts = now_iso()
            cur = conn.execute(
                """INSERT INTO Contact (phoneNumber, email, linkedId, linkPrecedence, createdAt, updatedAt, deletedAt)
                   VALUES (?, ?, NULL, 'primary', ?, ?, NULL)""",
                (phone, email, ts, ts)
            )
            conn.commit()
            new_id = cur.lastrowid
            return {
                "contact": {
                    "primaryContatctId": new_id,
                    "emails": [email] if email else [],
                    "phoneNumbers": [phone] if phone else [],
                    "secondaryContactIds": []
                }
            }

        # ------------------------------------------------------------------ #
        # Step 3 – collect the full cluster for every matched contact
        # ------------------------------------------------------------------ #
        # For each direct match, walk up to its root primary, then collect
        # all contacts in that cluster.

        def get_primary_id(contact) -> int:
            if contact["linkPrecedence"] == "primary":
                return contact["id"]
            return contact["linkedId"]

        primary_ids = set()
        for c in direct_matches:
            primary_ids.add(get_primary_id(c))

        # Fetch all primary contacts
        primaries = []
        for pid in primary_ids:
            row = conn.execute(
                "SELECT * FROM Contact WHERE id = ? AND deletedAt IS NULL", (pid,)
            ).fetchone()
            if row:
                primaries.append(row)

        # Sort primaries by createdAt ascending → oldest is THE primary
        # Use (createdAt, id) as tiebreaker for determinism
        primaries.sort(key=lambda r: (r["createdAt"], r["id"]))
        true_primary = primaries[0]
        true_primary_id = true_primary["id"]

        # Demote any extra primaries to secondary
        for p in primaries[1:]:
            ts = now_iso()
            conn.execute(
                """UPDATE Contact SET linkedId = ?, linkPrecedence = 'secondary', updatedAt = ?
                   WHERE id = ?""",
                (true_primary_id, ts, p["id"])
            )
            # Also re-link all contacts that pointed to the demoted primary
            conn.execute(
                """UPDATE Contact SET linkedId = ?, updatedAt = ?
                   WHERE linkedId = ? AND deletedAt IS NULL""",
                (true_primary_id, ts, p["id"])
            )

        conn.commit()

        # ------------------------------------------------------------------ #
        # Step 4 – fetch the complete cluster after any merges
        # ------------------------------------------------------------------ #
        cluster = conn.execute(
            """SELECT * FROM Contact
               WHERE (id = ? OR linkedId = ?) AND deletedAt IS NULL
               ORDER BY createdAt ASC""",
            (true_primary_id, true_primary_id)
        ).fetchall()

        # ------------------------------------------------------------------ #
        # Step 5 – check if the incoming request adds new information
        # ------------------------------------------------------------------ #
        existing_emails  = {r["email"]       for r in cluster if r["email"]}
        existing_phones  = {r["phoneNumber"] for r in cluster if r["phoneNumber"]}

        email_is_new = email and email not in existing_emails
        phone_is_new = phone and phone not in existing_phones

        if email_is_new or phone_is_new:
            ts = now_iso()
            conn.execute(
                """INSERT INTO Contact (phoneNumber, email, linkedId, linkPrecedence, createdAt, updatedAt, deletedAt)
                   VALUES (?, ?, ?, 'secondary', ?, ?, NULL)""",
                (phone, email, true_primary_id, ts, ts)
            )
            conn.commit()

            # Refresh cluster
            cluster = conn.execute(
                """SELECT * FROM Contact
                   WHERE (id = ? OR linkedId = ?) AND deletedAt IS NULL
                   ORDER BY createdAt ASC""",
                (true_primary_id, true_primary_id)
            ).fetchall()

        # ------------------------------------------------------------------ #
        # Step 6 – build response
        # ------------------------------------------------------------------ #
        primary_row = next(r for r in cluster if r["id"] == true_primary_id)

        emails = []
        phones = []
        secondary_ids = []

        # Primary contact's info goes first
        if primary_row["email"]:
            emails.append(primary_row["email"])
        if primary_row["phoneNumber"]:
            phones.append(primary_row["phoneNumber"])

        for row in cluster:
            if row["id"] == true_primary_id:
                continue
            secondary_ids.append(row["id"])
            if row["email"] and row["email"] not in emails:
                emails.append(row["email"])
            if row["phoneNumber"] and row["phoneNumber"] not in phones:
                phones.append(row["phoneNumber"])

        return {
            "contact": {
                "primaryContatctId": true_primary_id,
                "emails": emails,
                "phoneNumbers": phones,
                "secondaryContactIds": secondary_ids
            }
        }


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{self.address_string()}] {fmt % args}")

    def send_json(self, status: int, data: dict):
        body = json.dumps(data, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"status": "ok"})
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/identify":
            self.send_json(404, {"error": "Not found"})
            return

        length = int(self.headers.get("Content-Length", 0))
        body_raw = self.rfile.read(length)

        try:
            body = json.loads(body_raw)
        except json.JSONDecodeError:
            self.send_json(400, {"error": "Invalid JSON"})
            return

        email = body.get("email") or None
        phone = body.get("phoneNumber")
        if phone is not None:
            phone = str(phone) if phone else None  # accept number or string

        if not email and not phone:
            self.send_json(400, {"error": "At least one of email or phoneNumber is required"})
            return

        try:
            result = identify(email, phone)
            self.send_json(200, result)
        except Exception as exc:
            print(f"ERROR: {exc}")
            import traceback; traceback.print_exc()
            self.send_json(500, {"error": "Internal server error"})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    init_db()
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    print(f"✅  Bitespeed Identity Reconciliation Service")
    print(f"   Listening on http://0.0.0.0:{PORT}")
    print(f"   POST /identify  — reconcile contacts")
    print(f"   GET  /health    — health check")
    server.serve_forever()
