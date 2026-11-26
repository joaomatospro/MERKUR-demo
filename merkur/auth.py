"""Login for MERKUR: one username and password, remembered devices, lockout after wrong tries.

Passwords are stored only as a salted PBKDF2 hash. Each logged-in device gets a random
token in a cookie; the database keeps only a hash of it, so a copied database can't log in.

Forgot the password? On the Mac, in Terminal:
    cd ~/Documents/MERKUR && python3 -m merkur.auth reset
"""
import hashlib
import hmac
import secrets
import threading
from datetime import datetime, timedelta

COOKIE = "merkur_session"
REMEMBER_DAYS = 30
SHORT_HOURS = 12            # "remember this device" unticked
MAX_TRIES = 5               # wrong passwords from one address...
LOCK_MINUTES = 15           # ...lock it for this long
ITERATIONS = 600_000
CURRENT = threading.local()  # .user_id of whoever made the request being answered on this thread

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    username    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash     TEXT NOT NULL,             -- 'pbkdf2_sha256$iterations$salt$hash'
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,          -- sha256 of the cookie value
    user_id     INTEGER NOT NULL,
    device      TEXT NOT NULL DEFAULT '',  -- e.g. 'iPhone · Safari'
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    remember    INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS profile (
    user_id     INTEGER PRIMARY KEY,
    full_name   TEXT NOT NULL DEFAULT '',
    email       TEXT NOT NULL DEFAULT '',
    phone       TEXT NOT NULL DEFAULT '',
    birthday    TEXT NOT NULL DEFAULT '',  -- 'YYYY-MM-DD'
    address     TEXT NOT NULL DEFAULT '',
    city        TEXT NOT NULL DEFAULT '',
    country     TEXT NOT NULL DEFAULT '',
    emergency   TEXT NOT NULL DEFAULT ''   -- emergency contact, free text
);
CREATE TABLE IF NOT EXISTS recovery_codes (
    code_hash   TEXT PRIMARY KEY,          -- sha256 of the code; the code itself is shown once
    user_id     INTEGER NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS login_failures (
    ip          TEXT NOT NULL,
    at          TEXT NOT NULL
);
"""


def now():
    return datetime.now().replace(microsecond=0)


def iso(d):
    return d.isoformat(sep=" ")


def init(conn):
    conn.executescript(SCHEMA)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(users)")]
    if "role" not in cols:  # 2026-10-11: more than one person; the first login is the owner
        conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'member'")
        conn.execute("UPDATE users SET role='owner' WHERE id=(SELECT MIN(id) FROM users)")
        conn.commit()


def is_owner(conn, user_id):
    row = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
    return bool(row) and row["role"] == "owner"


def users(conn):
    return conn.execute("SELECT id, username, role, created_at FROM users ORDER BY id").fetchall()


def remove_user(conn, user_id):
    """Removes a person's login (never the owner). The shared data stays."""
    if is_owner(conn, user_id):
        return
    for table in ("sessions", "passkeys", "recovery_codes", "profile"):
        conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.commit()


def hash_password(pw, salt=None, iterations=ITERATIONS):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${h}"


def check_password(pw, stored):
    try:
        _algo, it, salt, _h = stored.split("$")
        return hmac.compare_digest(hash_password(pw, salt, int(it)), stored)
    except (ValueError, AttributeError):
        return False


def has_user(conn):
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def password_problem(pw):
    if len(pw) < 10:
        return "Use at least 10 characters."
    return ""


def create_user(conn, username, pw, role=None):
    """The very first login is the owner; everyone added later is a member."""
    role = role or ("member" if has_user(conn) else "owner")
    conn.execute("INSERT INTO users(username, pw_hash, role) VALUES (?,?,?)", (username.strip(), hash_password(pw), role))
    conn.commit()


def set_password(conn, user_id, pw):
    conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(pw), user_id))
    conn.commit()


# ---------- profile ----------

PROFILE_FIELDS = [("full_name", "Full name", "text", "name"), ("email", "Email", "email", "email"),
                  ("phone", "Phone", "tel", "tel"), ("birthday", "Birthday", "date", "bday"),
                  ("address", "Address", "text", "street-address"), ("city", "City", "text", "address-level2"),
                  ("country", "Country", "text", "country-name"), ("emergency", "Emergency contact", "text", "off")]


def get_profile(conn, user_id):
    row = conn.execute("SELECT * FROM profile WHERE user_id=?", (user_id,)).fetchone()
    return {k: (row[k] if row else "") for k, *_ in PROFILE_FIELDS}


def save_profile(conn, user_id, form):
    vals = [str(form.get(k, "")).strip()[:200] for k, *_ in PROFILE_FIELDS]
    cols = ", ".join(k for k, *_ in PROFILE_FIELDS)
    conn.execute(f"INSERT OR REPLACE INTO profile(user_id, {cols}) VALUES (?{', ?' * len(vals)})", [user_id] + vals)
    conn.commit()


# ---------- recovery codes (the offline way back in after a lost password) ----------

RECOVERY_COUNT = 10
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alikes (0/o, 1/l/i)


def _code_hash(code):
    return hashlib.sha256(code.replace("-", "").replace(" ", "").lower().encode()).hexdigest()


def new_recovery_codes(conn, user_id):
    """Replaces all codes with fresh ones and returns them; only their hashes are kept."""
    codes = ["-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3)) for _ in range(RECOVERY_COUNT)]
    conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
    conn.executemany("INSERT INTO recovery_codes(code_hash, user_id) VALUES (?,?)", [(_code_hash(c), user_id) for c in codes])
    conn.commit()
    return codes


def recovery_left(conn, user_id):
    return conn.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=?", (user_id,)).fetchone()[0]


def recover(conn, username, code, ip):
    """Uses up one recovery code. Returns (user_id or None, message)."""
    wait = locked_minutes(conn, ip)
    if wait:
        return None, f"Too many wrong tries. Try again in {wait} min."
    row = conn.execute("SELECT u.id FROM users u JOIN recovery_codes r ON r.user_id=u.id "
                       "WHERE u.username=? AND r.code_hash=?", (username.strip(), _code_hash(code))).fetchone()
    if row:
        conn.execute("DELETE FROM recovery_codes WHERE code_hash=?", (_code_hash(code),))
        conn.execute("DELETE FROM login_failures WHERE ip=?", (ip,))
        conn.commit()
        return row["id"], ""
    conn.execute("INSERT INTO login_failures(ip, at) VALUES (?,?)", (ip, iso(now())))
    conn.commit()
    return None, "That username and recovery code don't match."


# ---------- lockout ----------

def locked_minutes(conn, ip):
    """Minutes until this address may try again, 0 if it may now."""
    since = iso(now() - timedelta(minutes=LOCK_MINUTES))
    conn.execute("DELETE FROM login_failures WHERE at<?", (since,))
    rows = conn.execute("SELECT at FROM login_failures WHERE ip=? ORDER BY at", (ip,)).fetchall()
    if len(rows) < MAX_TRIES:
        return 0
    free_at = datetime.fromisoformat(rows[-MAX_TRIES]["at"]) + timedelta(minutes=LOCK_MINUTES)
    return max(1, int((free_at - now()).total_seconds() // 60) + 1)


def login(conn, username, pw, ip):
    """Returns (user_id or None, message)."""
    wait = locked_minutes(conn, ip)
    if wait:
        return None, f"Too many wrong tries. Try again in {wait} min."
    row = conn.execute("SELECT id, pw_hash FROM users WHERE username=?", (username.strip(),)).fetchone()
    if row and check_password(pw, row["pw_hash"]):
        conn.execute("DELETE FROM login_failures WHERE ip=?", (ip,))
        conn.commit()
        return row["id"], ""
    if not row:
        check_password(pw, hash_password("x"))  # same work either way, so timing doesn't reveal the username
    conn.execute("INSERT INTO login_failures(ip, at) VALUES (?,?)", (ip, iso(now())))
    conn.commit()
    left = MAX_TRIES - len(conn.execute("SELECT 1 FROM login_failures WHERE ip=?", (ip,)).fetchall())
    if left <= 0:
        return None, f"Too many wrong tries. Try again in {LOCK_MINUTES} min."
    return None, f"Wrong username or password. {left} {'try' if left == 1 else 'tries'} left."


# ---------- sessions ----------

def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def device_name(ua):
    ua = ua or ""
    dev = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Android" if "Android" in ua
           else "Mac" if "Macintosh" in ua else "Windows" if "Windows" in ua else "Linux" if "Linux" in ua else "Unknown device")
    br = ("Edge" if "Edg/" in ua else "Firefox" if ("Firefox" in ua or "FxiOS" in ua) else "Chrome" if ("Chrome" in ua or "CriOS" in ua)
          else "Safari" if "Safari" in ua else "")
    return f"{dev} · {br}" if br else dev


def start_session(conn, user_id, ua, ip, remember):
    token = secrets.token_urlsafe(32)
    t = now()
    life = timedelta(days=REMEMBER_DAYS) if remember else timedelta(hours=SHORT_HOURS)
    conn.execute("INSERT INTO sessions(token_hash, user_id, device, ip, created_at, last_seen, expires_at, remember) "
                 "VALUES (?,?,?,?,?,?,?,?)",
                 (token_hash(token), user_id, device_name(ua)[:60], ip, iso(t), iso(t), iso(t + life), 1 if remember else 0))
    conn.commit()
    return token, (int(life.total_seconds()) if remember else None)


def session_for(conn, token, ip=None):
    """The session row for a cookie value, or None if missing or expired. Updates last seen."""
    if not token:
        return None
    th = token_hash(token)
    row = conn.execute("SELECT * FROM sessions WHERE token_hash=?", (th,)).fetchone()
    if not row:
        return None
    t = now()
    if row["expires_at"] < iso(t):
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
        conn.commit()
        return None
    if row["last_seen"] < iso(t - timedelta(minutes=1)):
        conn.execute("UPDATE sessions SET last_seen=?, ip=COALESCE(?, ip) WHERE token_hash=?", (iso(t), ip, th))
        conn.commit()
    return row


def end_session(conn, token):
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token or ""),))
    conn.commit()


def end_all(conn, user_id, except_token=None):
    conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user_id, token_hash(except_token or "")))
    conn.commit()


def sessions_of(conn, user_id):
    conn.execute("DELETE FROM sessions WHERE expires_at<?", (iso(now()),))
    return conn.execute("SELECT rowid, * FROM sessions WHERE user_id=? ORDER BY last_seen DESC", (user_id,)).fetchall()


def cookie_header(token, max_age):
    parts = [f"{COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Strict"]
    if max_age is not None:
        parts.append(f"Max-Age={max_age}")
    return "; ".join(parts)


def clear_cookie_header():
    return f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"


def read_cookie(header):
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v
    return None


# ---------- Terminal: reset the password ----------

def _cli():
    import getpass
    import sys
    from .db import connect
    if sys.argv[1:] != ["reset"]:
        print("Usage: python3 -m merkur.auth reset")
        return
    conn = connect()
    init(conn)
    everyone = [r["username"] for r in conn.execute("SELECT username FROM users ORDER BY id")]
    if everyone:
        print("Logins: " + ", ".join(everyone))
    default = everyone[0] if everyone else ""
    name = input(f"Username to reset [{default}]: ").strip() or default
    user = conn.execute("SELECT id, username FROM users WHERE username=?", (name,)).fetchone()
    if everyone and not user:
        print("No login with that name.")
        return
    while True:
        pw = getpass.getpass("New password: ")
        problem = password_problem(pw)
        if problem:
            print(problem)
        elif pw != getpass.getpass("Again: "):
            print("They don't match.")
        else:
            break
    if user:
        conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(pw), user["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
        conn.commit()
    else:
        create_user(conn, name, pw)
    print(f"Done. {name} was logged out everywhere; log in again with the new password.")


if __name__ == "__main__":
    _cli()
