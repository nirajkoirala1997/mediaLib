"""Personal: the password-locked tier (organize.PERSONAL).

The password is never stored. meta 'personal_pw' holds a scrypt hash with a random salt. An unlock gives an
in-memory session token, sent as the HttpOnly cookie COOKIE. Each token belongs to one client: "local" for the
Mac, or a phone's session id. A phone token stops working as soon as that phone session ends (disconnect). A
session locks after IDLE_S without Personal activity. Restarting the server, unplugging the drive or changing the
password locks everything.

This locks access inside photolib. The files in Photos/.photolib-personal are not encrypted on disk.
"""
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time

COOKIE = "photolib_personal"
IDLE_S = 15 * 60
MIN_LEN = 4
FREE_TRIES = 5
BASE_WAIT_S = 30
MAX_WAIT_S = 15 * 60
_N, _R, _P = 2 ** 14, 8, 1

_lock = threading.Lock()
_sessions = {}                       # token -> {"owner": str, "expires": float}
_fails = {"n": 0, "until": 0.0}
clock = time.time                    # tests patch this


class Error(Exception):
    pass


class Wait(Error):
    def __init__(self, s):
        super().__init__(f"Too many wrong passwords. Try again in {int(s) + 1} s.")
        self.retry_after = int(s) + 1


def _hash(pw, salt, n=_N, r=_R, p=_P):
    return hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def _record(db):
    row = db.execute("SELECT value FROM meta WHERE key = 'personal_pw'").fetchone()
    return json.loads(row[0]) if row else None


def _store(db, pw):
    salt = secrets.token_bytes(16)
    rec = {"salt": base64.b64encode(salt).decode(), "n": _N, "r": _R, "p": _P,
           "hash": base64.b64encode(_hash(pw, salt)).decode()}
    with db:
        db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('personal_pw', ?)", (json.dumps(rec),))


def _verify(db, pw):
    rec = _record(db)
    if not rec or not isinstance(pw, str):
        return False
    want = base64.b64decode(rec["hash"])
    got = _hash(pw, base64.b64decode(rec["salt"]), rec["n"], rec["r"], rec["p"])
    return hmac.compare_digest(want, got)


def configured(db):
    return _record(db) is not None


def _check_new(pw, confirm):
    if not isinstance(pw, str) or len(pw) < MIN_LEN:
        raise Error(f"Use at least {MIN_LEN} characters.")
    if pw != confirm:
        raise Error("The two passwords don't match.")


def _new_token(owner):
    tok = secrets.token_urlsafe(32)
    _sessions[tok] = {"owner": owner, "expires": clock() + IDLE_S}
    return tok


def setup(db, pw, confirm, owner):
    """Set the first password and unlock for `owner`. Refused once a password exists."""
    _check_new(pw, confirm)
    with _lock:
        if configured(db):
            raise Error("A Personal password is already set.")
        _store(db, pw)
        return _new_token(owner)


def _wait_left():
    return max(0.0, _fails["until"] - clock())


def unlock(db, pw, owner):
    """A session token for `owner`, or Error / Wait. After FREE_TRIES wrong passwords each try waits longer
    (30 s, 60 s, ... up to 15 min); during a wait the password is not even checked."""
    with _lock:
        if not configured(db):
            raise Error("No Personal password is set yet.")
        left = _wait_left()
        if left > 0:
            raise Wait(left)
        if not _verify(db, pw):
            _fails["n"] += 1
            over = _fails["n"] - FREE_TRIES
            if over >= 0:
                _fails["until"] = clock() + min(MAX_WAIT_S, BASE_WAIT_S * 2 ** over)
                raise Wait(_wait_left())
            raise Error("Wrong password.")
        _fails.update(n=0, until=0.0)
        return _new_token(owner)


def check(token, owner, touch=True):
    """True when `token` is a live session of `owner`. Refreshes the idle timer unless touch=False."""
    if not token:
        return False
    with _lock:
        s = _sessions.get(token)
        if not s or s["owner"] != owner:
            return False
        now = clock()
        if now >= s["expires"]:
            del _sessions[token]
            return False
        if touch:
            s["expires"] = now + IDLE_S
        return True


def expires_at(token):
    with _lock:
        s = _sessions.get(token)
        return int(s["expires"]) if s else None


def lock(token):
    with _lock:
        _sessions.pop(token, None)


def lock_phones():
    """End every phone's Personal session (Disconnect). A phone session id dying ends its token anyway."""
    with _lock:
        for t in [t for t, s in _sessions.items() if s["owner"] != "local"]:
            del _sessions[t]


def lock_all():
    with _lock:
        _sessions.clear()


def change(db, token, owner, old, new, confirm):
    """Change the password (current one needed). Locks every session, then unlocks for `owner` again."""
    if not check(token, owner):
        raise Error("Personal is locked.")
    _check_new(new, confirm)
    with _lock:
        if not _verify(db, old):
            raise Error("The current password is wrong.")
        _store(db, new)
        _sessions.clear()
        return _new_token(owner)


def status(db, token, owner):
    ok = check(token, owner, touch=False)
    return {"configured": configured(db), "unlocked": ok, "expires_at": expires_at(token) if ok else None}
