"""
Tests for Bitespeed Identity Reconciliation – covers all PDF scenarios.
Runs the logic directly (no HTTP) for speed.
"""

import os, sys
os.environ["DB_PATH"] = ":memory:"   # fresh in-memory DB per run

# patch get_db to reuse a single in-memory connection
import sqlite3

_conn = sqlite3.connect(":memory:")
_conn.row_factory = sqlite3.Row

import app as svc

svc.DB_PATH = ":memory:"

# Override get_db to return persistent in-memory connection
def get_db_mock():
    return _conn

svc.get_db = get_db_mock

# init schema
svc.init_db()


def reset_db():
    global _conn
    _conn.execute("DELETE FROM Contact")
    _conn.execute("DELETE FROM sqlite_sequence WHERE name='Contact'")
    _conn.commit()


PASS = 0
FAIL = 0

def check(label, actual, expected):
    global PASS, FAIL
    ok = True
    for k, v in expected.items():
        a = actual["contact"][k]
        if isinstance(v, list) and isinstance(a, list):
            # order-sensitive only for first element; rest is set comparison
            if v and a and v[0] != a[0]:
                ok = False
            elif set(v) != set(a):
                ok = False
        elif a != v:
            ok = False
    if ok:
        PASS += 1
        print(f"  ✅  {label}")
    else:
        FAIL += 1
        print(f"  ❌  {label}")
        print(f"       expected: {expected}")
        print(f"       got:      {actual['contact']}")


# ===========================================================================
print("\n── Scenario 1: New customer (no existing contacts) ──")
reset_db()
r = svc.identify("lorraine@hillvalley.edu", "123456")
check("Creates primary contact",            r, {"primaryContatctId": 1, "secondaryContactIds": []})
check("Email in list",                      r, {"emails": ["lorraine@hillvalley.edu"]})
check("Phone in list",                      r, {"phoneNumbers": ["123456"]})

# ===========================================================================
print("\n── Scenario 2: New info on existing contact → secondary created ──")
# lorraine already in DB from scenario 1
r = svc.identify("mcfly@hillvalley.edu", "123456")
check("Primary stays id=1",                 r, {"primaryContatctId": 1})
check("Both emails present",                r, {"emails": ["lorraine@hillvalley.edu", "mcfly@hillvalley.edu"]})
check("Phone deduplicated",                 r, {"phoneNumbers": ["123456"]})
check("Secondary id=2 created",            r, {"secondaryContactIds": [2]})

# ===========================================================================
print("\n── Scenario 3: Exact duplicate request → no new row ──")
before = _conn.execute("SELECT COUNT(*) FROM Contact").fetchone()[0]
r = svc.identify("mcfly@hillvalley.edu", "123456")
after  = _conn.execute("SELECT COUNT(*) FROM Contact").fetchone()[0]
check("No new row created",                 r, {"primaryContatctId": 1})
assert before == after, f"Row count changed: {before} → {after}"
print(f"  ✅  Row count unchanged ({before})")

# ===========================================================================
print("\n── Scenario 4: Query with only phone ──")
r = svc.identify(None, "123456")
check("Resolves by phone only",             r, {"primaryContatctId": 1})

# ===========================================================================
print("\n── Scenario 5: Query with only email (primary) ──")
r = svc.identify("lorraine@hillvalley.edu", None)
check("Resolves by email (primary)",        r, {"primaryContatctId": 1})

# ===========================================================================
print("\n── Scenario 6: Query with only email (secondary) ──")
r = svc.identify("mcfly@hillvalley.edu", None)
check("Resolves by email (secondary)",      r, {"primaryContatctId": 1})

# ===========================================================================
print("\n── Scenario 7: Two separate primaries merge when linked by request ──")
reset_db()

# Insert two independent primaries (id=11 is OLDER → should stay primary)
ts1 = "2023-04-11 00:00:00.374000+00"
ts2 = "2023-04-21 05:30:00.110000+00"
_conn.execute("INSERT INTO Contact VALUES (11,'919191','george@hillvalley.edu',NULL,'primary',?,?,NULL)", (ts1,ts1))
_conn.execute("INSERT INTO Contact VALUES (27,'717171','biffsucks@hillvalley.edu',NULL,'primary',?,?,NULL)", (ts2,ts2))
_conn.commit()

r = svc.identify("george@hillvalley.edu", "717171")
check("Older contact stays primary (id=11)", r, {"primaryContatctId": 11})
check("Both emails present",                 r, {"emails": ["george@hillvalley.edu", "biffsucks@hillvalley.edu"]})
check("Both phones present",                 r, {"phoneNumbers": ["919191", "717171"]})
check("id=27 becomes secondary",             r, {"secondaryContactIds": [27]})

# verify DB state
row27 = _conn.execute("SELECT * FROM Contact WHERE id=27").fetchone()
assert row27["linkPrecedence"] == "secondary", "id=27 should be secondary"
assert row27["linkedId"] == 11, "id=27 linkedId should be 11"
print("  ✅  DB state: id=27 correctly demoted to secondary")

# ===========================================================================
print(f"\n{'='*50}")
print(f"Results: {PASS} passed, {FAIL} failed")
if FAIL:
    sys.exit(1)
