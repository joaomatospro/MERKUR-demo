"""Face ID / Touch ID login (WebAuthn passkeys), standard library only.

The phone or Mac keeps the private key in its secure chip; MERKUR stores only the public
key and checks a fresh signature at every login. Browsers allow this only on a secure
address: http://localhost on the Mac, or https:// on a real name (not a bare IP).
"""
import base64
import hashlib
import json
import secrets
import threading
import time
from datetime import datetime
from urllib.parse import urlparse

SCHEMA = """
CREATE TABLE IF NOT EXISTS passkeys (
    cred_id     TEXT PRIMARY KEY,          -- base64url credential id
    user_id     INTEGER NOT NULL,
    rp_id       TEXT NOT NULL,             -- the host name it was made for
    x           TEXT NOT NULL,             -- public key, P-256, hex
    y           TEXT NOT NULL,
    sign_count  INTEGER NOT NULL DEFAULT 0,
    name        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    last_used   TEXT NOT NULL DEFAULT ''
);
"""
TIMEOUT = 120  # seconds a challenge stays valid


class Invalid(Exception):
    pass


def init(conn):
    conn.executescript(SCHEMA)


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- where passkeys can work ----------

def rp_for_host(host_header):
    """(rp_id, expected origin) for the address the browser used, or (None, reason)."""
    hostname = urlparse("//" + (host_header or "")).hostname or ""
    if not hostname:
        return None, "Unknown address."
    if hostname.replace(".", "").isdigit() or ":" in hostname:
        return None, "Face ID / Touch ID needs a name, not a number address."
    return hostname, None


def origin_ok(origin, rp_id):
    u = urlparse(origin or "")
    if u.hostname != rp_id:
        return False
    return u.scheme == "https" or (u.scheme == "http" and rp_id == "localhost")


# ---------- challenges (kept in memory, valid for two minutes) ----------

_lock = threading.Lock()
_challenges = {}


def new_challenge(key, rp_id, **extra):
    ch = secrets.token_bytes(32)
    with _lock:
        t = time.time()
        for k in [k for k, v in _challenges.items() if v["expires"] < t]:
            del _challenges[k]
        _challenges[key] = dict(extra, challenge=ch, rp_id=rp_id, expires=t + TIMEOUT)
    return ch


def take_challenge(key):
    with _lock:
        c = _challenges.pop(key, None)
    if not c or c["expires"] < time.time():
        raise Invalid("That took too long. Try again.")
    return c


# ---------- CBOR (only what authenticators send) ----------

def cbor_decode(data):
    value, pos = _cbor(data, 0)
    return value, pos


def _cbor(d, i):
    if i >= len(d):
        raise Invalid("Truncated data.")
    ib = d[i]
    major, info = ib >> 5, ib & 31
    i += 1
    if info < 24:
        val = info
    elif info in (24, 25, 26, 27):
        n = 1 << (info - 24)
        if i + n > len(d):
            raise Invalid("Truncated data.")
        val = int.from_bytes(d[i:i + n], "big")
        i += n
    else:
        raise Invalid("Unsupported data.")
    if major == 0:
        return val, i
    if major == 1:
        return -1 - val, i
    if major in (2, 3):
        if i + val > len(d):
            raise Invalid("Truncated data.")
        raw = bytes(d[i:i + val])
        return (raw if major == 2 else raw.decode()), i + val
    if major == 4:
        out = []
        for _ in range(val):
            v, i = _cbor(d, i)
            out.append(v)
        return out, i
    if major == 5:
        out = {}
        for _ in range(val):
            k, i = _cbor(d, i)
            v, i = _cbor(d, i)
            out[k] = v
        return out, i
    if major == 7:
        return {20: False, 21: True, 22: None}.get(info), i
    raise Invalid("Unsupported data.")


# ---------- P-256 signature check ----------

P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
A = P - 3
B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
     0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def on_curve(pt):
    x, y = pt
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if p1 == p2:
        m = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (m * m - x1 - x2) % P
    return x3, (m * (x1 - x3) - y1) % P


def _mul(k, pt):
    out = None
    while k:
        if k & 1:
            out = _add(out, pt)
        pt = _add(pt, pt)
        k >>= 1
    return out


def der_sig(sig):
    """(r, s) from an ASN.1 DER ECDSA signature."""
    try:
        if sig[0] != 0x30 or sig[1] != len(sig) - 2:
            raise ValueError
        i, out = 2, []
        for _ in range(2):
            if sig[i] != 0x02:
                raise ValueError
            n = sig[i + 1]
            out.append(int.from_bytes(sig[i + 2:i + 2 + n], "big"))
            i += 2 + n
        if i != len(sig):
            raise ValueError
        return out[0], out[1]
    except (ValueError, IndexError):
        raise Invalid("Bad signature.")


def verify_p256(x, y, message, sig):
    r, s = der_sig(sig)
    if not (1 <= r < N and 1 <= s < N) or not on_curve((x, y)):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, N)
    pt = _add(_mul(z * w % N, G), _mul(r * w % N, (x, y)))
    return pt is not None and pt[0] % N == r


# ---------- WebAuthn checks ----------

def _client_data(raw, kind, challenge, rp_id):
    try:
        cd = json.loads(raw)
    except ValueError:
        raise Invalid("Bad response.")
    if cd.get("type") != kind:
        raise Invalid("Bad response type.")
    if not secrets.compare_digest(unb64u(cd.get("challenge", "")), challenge):
        raise Invalid("Challenge mismatch. Try again.")
    if not origin_ok(cd.get("origin"), rp_id):
        raise Invalid("Wrong address for this passkey.")
    return cd


def _auth_data(ad, rp_id):
    if len(ad) < 37 or ad[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise Invalid("Passkey is for another address.")
    flags = ad[32]
    if not flags & 0x01 or not flags & 0x04:  # user present, user verified (Face ID / Touch ID / passcode)
        raise Invalid("Face ID / Touch ID was not confirmed.")
    return flags, int.from_bytes(ad[33:37], "big")


def finish_register(conn, user_id, challenge, rp_id, client_data, attestation, name):
    _client_data(client_data, "webauthn.create", challenge, rp_id)
    att, _ = cbor_decode(attestation)
    if not isinstance(att, dict) or not isinstance(att.get("authData"), bytes):
        raise Invalid("Bad response.")
    ad = att["authData"]
    flags, count = _auth_data(ad, rp_id)
    if not flags & 0x40:
        raise Invalid("No key in response.")
    n = int.from_bytes(ad[53:55], "big")
    cred_id = ad[55:55 + n]
    key, _ = cbor_decode(ad[55 + n:])
    if not (isinstance(key, dict) and key.get(1) == 2 and key.get(3) == -7 and key.get(-1) == 1):
        raise Invalid("This device uses a key type MERKUR doesn't support.")
    x, y = int.from_bytes(key[-2], "big"), int.from_bytes(key[-3], "big")
    if not on_curve((x, y)):
        raise Invalid("Bad key.")
    conn.execute("INSERT OR REPLACE INTO passkeys(cred_id, user_id, rp_id, x, y, sign_count, name) VALUES (?,?,?,?,?,?,?)",
                 (b64u(cred_id), user_id, rp_id, format(x, "x"), format(y, "x"), count, (name or "Passkey")[:60]))
    conn.commit()


def finish_login(conn, challenge, rp_id, cred_id, client_data, auth_data, signature):
    """Returns the user id when the signature checks out."""
    row = conn.execute("SELECT * FROM passkeys WHERE cred_id=? AND rp_id=?", (cred_id, rp_id)).fetchone()
    if not row:
        raise Invalid("This passkey isn't known to MERKUR. Log in with your password and add it again.")
    _client_data(client_data, "webauthn.get", challenge, rp_id)
    _flags, count = _auth_data(auth_data, rp_id)
    msg = auth_data + hashlib.sha256(client_data).digest()
    if not verify_p256(int(row["x"], 16), int(row["y"], 16), msg, signature):
        raise Invalid("Signature check failed.")
    if count and count <= row["sign_count"]:
        raise Invalid("This passkey looks copied. Remove it and add it again.")
    conn.execute("UPDATE passkeys SET sign_count=?, last_used=? WHERE cred_id=?",
                 (count, datetime.now().strftime("%Y-%m-%d %H:%M"), cred_id))
    conn.commit()
    return row["user_id"]
