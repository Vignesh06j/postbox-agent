"""Single-owner identity and revocable JWT sessions for a local workspace."""

import hashlib
import re
import secrets
import time

import jwt
from werkzeug.security import check_password_hash, generate_password_hash

COOKIE = "postbox_auth"
SESSION_SECONDS = 8 * 60 * 60
CLOSINGS = ("Regards", "Best regards", "Kind regards", "Thanks", "Sincerely", "None")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class Accounts:
    def __init__(self, queue, secret):
        self.queue = queue
        self.key = hashlib.sha256(b"postbox-jwt:" + secret.encode()).digest()
        self.dummy_hash = generate_password_hash(secrets.token_urlsafe(24))
        with queue.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS owner_account (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL, closing TEXT NOT NULL DEFAULT 'Best regards'
                );
                CREATE TABLE IF NOT EXISTS owner_sessions (
                    jti TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(owner_account)")}
            if "about_me" not in columns:
                db.execute("ALTER TABLE owner_account ADD COLUMN about_me TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def validate_name(name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
            raise ValueError("Enter a single-line name of 1 to 80 characters.")
        return name.strip()

    def owner(self):
        with self.queue.connect() as db:
            row = db.execute("SELECT name, email, closing, about_me FROM owner_account WHERE id=1").fetchone()
        return dict(row) if row else None

    def reply_profile(self):
        owner = self.owner()
        return {key: owner[key] for key in ("name", "closing", "about_me")} if owner else {}

    def register(self, name, email, password):
        name = self.validate_name(name)
        email = email.strip().casefold()
        if len(email) > 254 or not EMAIL.fullmatch(email):
            raise ValueError("Enter a valid email address.")
        if not 12 <= len(password) <= 128:
            raise ValueError("Use a password of 12 to 128 characters.")
        with self.queue.connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO owner_account(id,name,email,password_hash) VALUES (1,?,?,?)",
                (name, email, generate_password_hash(password)),
            )
            if cursor.rowcount != 1:
                raise ValueError("This workspace already has an owner. Sign in instead.")

    def authenticate(self, email, password):
        if len(email) > 254 or len(password) > 128:
            return False
        with self.queue.connect() as db:
            row = db.execute("SELECT password_hash FROM owner_account WHERE email=?",
                             (email.strip().casefold(),)).fetchone()
        valid = check_password_hash(row[0] if row else self.dummy_hash, password)
        return bool(row and valid)

    def update_profile(self, name, closing, about_me=None):
        name = self.validate_name(name)
        if closing not in CLOSINGS:
            raise ValueError("Choose one of the available reply closings.")
        with self.queue.connect() as db:
            if about_me is None:
                db.execute("UPDATE owner_account SET name=?,closing=? WHERE id=1", (name, closing))
            else:
                if not isinstance(about_me, str) or len(about_me) > 2000:
                    raise ValueError("About me must be at most 2,000 characters.")
                db.execute("UPDATE owner_account SET name=?,closing=?,about_me=? WHERE id=1",
                           (name, closing, about_me.strip()))
        return self.owner()

    def issue(self):
        now = int(time.time())
        jti = secrets.token_urlsafe(32)
        expires = now + SESSION_SECONDS
        with self.queue.connect() as db:
            db.execute("DELETE FROM owner_sessions WHERE expires_at<=?", (now,))
            db.execute("INSERT INTO owner_sessions VALUES (?,?)", (jti, expires))
        return jwt.encode({"sub": "1", "jti": jti, "iat": now, "exp": expires,
                           "iss": "postbox-local"}, self.key, algorithm="HS256")

    def validate(self, token):
        if not token:
            return None
        try:
            claims = jwt.decode(token, self.key, algorithms=["HS256"], issuer="postbox-local",
                                options={"require": ["sub", "jti", "iat", "exp", "iss"]})
        except jwt.InvalidTokenError:
            return None
        if claims["sub"] != "1":
            return None
        with self.queue.connect() as db:
            active = db.execute("SELECT 1 FROM owner_sessions, owner_account WHERE jti=? AND expires_at>?",
                                (claims["jti"], int(time.time()))).fetchone()
        return claims["jti"] if active else None

    def revoke(self, jti):
        with self.queue.connect() as db:
            db.execute("DELETE FROM owner_sessions WHERE jti=?", (jti,))
