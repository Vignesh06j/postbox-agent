"""Display preferences and revocable browser sessions for a local workspace."""

import hashlib
import secrets
import time

import jwt

COOKIE = "postbox_auth"
SESSION_SECONDS = 8 * 60 * 60
CLOSINGS = ("Regards", "Best regards", "Kind regards", "Thanks", "Sincerely", "None")


class Accounts:
    def __init__(self, queue, secret):
        self.queue = queue
        self.key = hashlib.sha256(b"postbox-jwt:" + secret.encode()).digest()
        with queue.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS owner_profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    name TEXT NOT NULL, closing TEXT NOT NULL DEFAULT 'Best regards',
                    about_me TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS owner_sessions (
                    jti TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(owner_account)")}
            if columns:
                about = "about_me" if "about_me" in columns else "''"
                db.execute(f"INSERT OR IGNORE INTO owner_profile (id,name,closing,about_me) "
                           f"SELECT id,name,closing,{about} FROM owner_account WHERE id=1")

    @staticmethod
    def validate_name(name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
            raise ValueError("Enter a single-line name of 1 to 80 characters.")
        return name.strip()

    def owner(self):
        with self.queue.connect() as db:
            row = db.execute("SELECT name, closing, about_me FROM owner_profile WHERE id=1").fetchone()
        return dict(row) if row else None

    def reply_profile(self):
        owner = self.owner()
        return {key: owner[key] for key in ("name", "closing", "about_me")} if owner else {}

    def create_profile(self, name):
        name = self.validate_name(name)
        with self.queue.connect() as db:
            db.execute("INSERT OR IGNORE INTO owner_profile(id,name) VALUES (1,?)", (name,))

    def update_profile(self, name, closing, about_me=None):
        name = self.validate_name(name)
        if closing not in CLOSINGS:
            raise ValueError("Choose one of the available reply closings.")
        with self.queue.connect() as db:
            if about_me is None:
                db.execute("UPDATE owner_profile SET name=?,closing=? WHERE id=1", (name, closing))
            else:
                if not isinstance(about_me, str) or len(about_me) > 2000:
                    raise ValueError("About me must be at most 2,000 characters.")
                db.execute("UPDATE owner_profile SET name=?,closing=?,about_me=? WHERE id=1",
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
            active = db.execute("SELECT 1 FROM owner_sessions, owner_profile WHERE jti=? AND expires_at>?",
                                (claims["jti"], int(time.time()))).fetchone()
        return claims["jti"] if active else None

    def revoke(self, jti):
        with self.queue.connect() as db:
            db.execute("DELETE FROM owner_sessions WHERE jti=?", (jti,))
