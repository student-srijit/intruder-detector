"""User accounts for the console and the phone app: SQLite, salted PBKDF2 password hashes, opaque session tokens,
roles and an audit log. Pure standard library.

Roles:  owner (first account; everything, manages people)  >  admin (edit cameras/zones)  >  viewer (watch only).
Only a hash of each session token is stored, so a leaked database cannot be replayed as logins.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time

ROLES = ("owner", "admin", "viewer")
SESSION_DAYS = 60
PBKDF2_ROUNDS = 200_000
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  salt BLOB NOT NULL,
  pw_hash BLOB NOT NULL,
  role TEXT NOT NULL DEFAULT 'viewer',
  status TEXT NOT NULL DEFAULT 'active',
  created REAL NOT NULL,
  last_login REAL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  device TEXT,
  created REAL NOT NULL,
  last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  actor TEXT,
  action TEXT NOT NULL,
  detail TEXT
);
"""


class AuthError(ValueError):
    """A message that is safe to show to the user."""


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, path: str, allow_signup: bool = True, require_approval: bool = True, owner_email: str = ""):
        self.owner_email = (owner_email or "").strip().lower()   # if set, ONLY this email can create the first (owner) account
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.allow_signup = allow_signup
        self.require_approval = require_approval      # new sign-ups wait until the owner approves them
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=15)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        cols = [r[1] for r in self._db.execute("PRAGMA table_info(users)")]
        if "status" not in cols:                       # database created before approvals existed
            self._db.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
            self._db.commit()
        self._fails: dict = {}                         # email/ip -> (count, first_ts) for login throttling

    # ---------- helpers ----------
    def _q(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def audit(self, actor: str, action: str, detail: str = ""):
        self._q("INSERT INTO audit(ts, actor, action, detail) VALUES (?,?,?,?)", (time.time(), actor, action, detail[:300]))

    def count(self) -> int:
        return self._q("SELECT COUNT(*) FROM users").fetchone()[0]

    @staticmethod
    def public(u) -> dict:
        return {"id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"]}

    # ---------- sign up / in ----------
    def pending_count(self) -> int:
        return self._q("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0]

    def pending(self) -> list:
        return [dict(r) for r in self._q("SELECT id, name, email FROM users WHERE status='pending' ORDER BY id").fetchall()]

    def register(self, email: str, name: str, password: str, device: str = "") -> tuple[str, dict]:
        """Returns (token, user). The token is "" when the account must first be approved by the owner."""
        email = (email or "").strip().lower()
        name = re.sub(r"\s+", " ", (name or "").strip())[:60]
        if not EMAIL_RE.match(email):
            raise AuthError("Enter a valid email address")
        if len(name) < 2:
            raise AuthError("Enter your name")
        if len(password or "") < 8:
            raise AuthError("Password must be at least 8 characters")
        first = self.count() == 0
        if first and self.owner_email and email != self.owner_email:
            raise AuthError("Only the registered owner can create the first account on this server")
        if not first and not self.allow_signup:
            raise AuthError("Sign-up is closed. Ask the owner to create your account")
        salt = secrets.token_bytes(16)
        try:
            status = "pending" if (self.require_approval and not first) else "active"
            self._q("INSERT INTO users(email, name, salt, pw_hash, role, status, created) VALUES (?,?,?,?,?,?,?)",
                    (email, name, salt, _hash(password, salt), "owner" if first else "viewer", status, time.time()))
        except sqlite3.IntegrityError:
            raise AuthError("An account with this email already exists") from None
        self.audit(email, "register", "owner" if first else f"viewer ({status})")
        if status == "pending":
            return "", {"email": email, "name": name, "role": "viewer", "status": "pending"}
        return self.login(email, password, device)

    def login(self, email: str, password: str, device: str = "", ip: str = "") -> tuple[str, dict]:
        email = (email or "").strip().lower()
        for k in (email, ip):
            n, t0 = self._fails.get(k, (0, 0))
            if n >= 6 and time.time() - t0 < 300:
                raise AuthError("Too many attempts. Try again in a few minutes")
        row = self._q("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        ok = row is not None and hmac.compare_digest(_hash(password or "", row["salt"]), row["pw_hash"])
        if row is None:
            _hash(password or "", b"\0" * 16)          # same work either way, so timing doesn't reveal which emails exist
        if not ok:
            for k in filter(None, (email, ip)):
                n, t0 = self._fails.get(k, (0, time.time()))
                self._fails[k] = (n + 1, t0 if n else time.time())
            self.audit(email, "login_failed", ip)
            raise AuthError("Wrong email or password")
        if row["status"] == "pending":
            raise AuthError("Your account is waiting for the owner's approval. You'll be able to sign in once it is approved")
        for k in (email, ip):
            self._fails.pop(k, None)
        token = secrets.token_urlsafe(32)
        now = time.time()
        self._q("INSERT INTO sessions(token_hash, user_id, device, created, last_seen) VALUES (?,?,?,?,?)",
                (_th(token), row["id"], (device or "")[:60], now, now))
        self._q("UPDATE users SET last_login=? WHERE id=?", (now, row["id"]))
        self.audit(email, "login", device)
        return token, self.public(row)

    def user_for(self, token: str):
        """The user row for a session token, or None. Sliding expiry."""
        if not token or len(token) > 100:
            return None
        row = self._q("SELECT u.*, s.last_seen AS seen FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
                      (_th(token),)).fetchone()
        if row is None:
            return None
        now = time.time()
        if now - row["seen"] > SESSION_DAYS * 86400:
            self._q("DELETE FROM sessions WHERE token_hash=?", (_th(token),))
            return None
        if now - row["seen"] > 300:
            self._q("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, _th(token)))
        return row

    def logout(self, token: str):
        self._q("DELETE FROM sessions WHERE token_hash=?", (_th(token),))

    # ---------- people (owner) ----------
    def users(self) -> list:
        rows = self._q("SELECT u.id, u.email, u.name, u.role, u.status, u.created, u.last_login, "
                       "(SELECT COUNT(*) FROM sessions s WHERE s.user_id=u.id) AS sessions FROM users u ORDER BY u.id").fetchall()
        return [dict(r) for r in rows]

    def set_role(self, actor: str, user_id: int, role: str):
        if role not in ROLES or role == "owner":
            raise AuthError("Unknown role")
        row = self._q("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("No such user")
        if row["role"] == "owner":
            raise AuthError("The owner's role cannot be changed")
        self._q("UPDATE users SET role=? WHERE id=?", (role, user_id))
        self.audit(actor, "role", f"{row['email']} -> {role}")

    def approve(self, actor: str, user_id: int):
        row = self._q("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("No such user")
        self._q("UPDATE users SET status='active' WHERE id=?", (user_id,))
        self.audit(actor, "approve", row["email"])

    def remove(self, actor: str, user_id: int):
        row = self._q("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("No such user")
        if row["role"] == "owner":
            raise AuthError("The owner cannot be removed")
        self._q("DELETE FROM sessions WHERE user_id=?", (user_id,))
        self._q("DELETE FROM users WHERE id=?", (user_id,))
        self.audit(actor, "remove_user", row["email"])

    def change_password(self, user_id: int, old: str, new: str):
        row = self._q("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None or not hmac.compare_digest(_hash(old or "", row["salt"]), row["pw_hash"]):
            raise AuthError("Current password is wrong")
        if len(new or "") < 8:
            raise AuthError("New password must be at least 8 characters")
        salt = secrets.token_bytes(16)
        self._q("UPDATE users SET salt=?, pw_hash=? WHERE id=?", (salt, _hash(new, salt), user_id))
        self.audit(row["email"], "password_changed")

    def recent_audit(self, limit: int = 50) -> list:
        return [dict(r) for r in self._q("SELECT ts, actor, action, detail FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
