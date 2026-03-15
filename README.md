# Bitespeed Identity Reconciliation Service

A backend web service that identifies and links customer contacts across multiple purchases — even when different email addresses or phone numbers are used.

## Tech Stack

- **Runtime**: Python 3 (stdlib only — no external dependencies)
- **Database**: SQLite (via built-in `sqlite3` module)
- **Server**: Built-in `http.server`

## Getting Started

```bash
# Run the server (default port 3000)
python3 app.py

# Custom port
PORT=8080 python3 app.py

# Run tests
python3 test.py
```

## API

### `POST /identify`

Accepts JSON body with at least one of `email` or `phoneNumber`:

```json
{
  "email": "mcfly@hillvalley.edu",
  "phoneNumber": "123456"
}
```

Returns the consolidated contact:

```json
{
  "contact": {
    "primaryContatctId": 1,
    "emails": ["lorraine@hillvalley.edu", "mcfly@hillvalley.edu"],
    "phoneNumbers": ["123456"],
    "secondaryContactIds": [23]
  }
}
```

### `GET /health`

Returns `{"status": "ok"}`.

## Reconciliation Logic

1. **No match** → create a new `primary` contact.
2. **Match found, no new info** → return existing consolidated cluster.
3. **Match found, new info** → create a `secondary` contact linked to the oldest primary.
4. **Two separate primaries linked** → demote the newer one to `secondary` and merge their clusters.

## Database Schema

```sql
CREATE TABLE Contact (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    phoneNumber    TEXT,
    email          TEXT,
    linkedId       INTEGER,               -- FK to primary contact
    linkPrecedence TEXT NOT NULL,         -- 'primary' | 'secondary'
    createdAt      TEXT NOT NULL,
    updatedAt      TEXT NOT NULL,
    deletedAt      TEXT                   -- soft delete
);
```

## Deployment (Render.com)

1. Push this repo to GitHub.
2. Create a new **Web Service** on [render.com](https://render.com).
3. Set **Build Command**: *(leave empty)*
4. Set **Start Command**: `python3 app.py`
5. Add environment variable `PORT` (Render sets this automatically).
6. The live endpoint will be: `https://<your-app>.onrender.com/identify`
