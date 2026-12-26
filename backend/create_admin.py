"""Create the first administrator without exposing a public role escalation route."""
import getpass
import re

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.main import Role, SessionLocal, User, engine, password_hash, record_audit

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def main():
    tables = set(inspect(engine).get_table_names())
    if "users" not in tables:
        raise SystemExit("Database schema is not initialized. Run 'alembic upgrade head' first.")
    email = input("Administrator email: ").strip().lower()
    if not _EMAIL_RE.match(email) or len(email) > 255:
        raise SystemExit("Enter a valid administrator email address")
    name = input("Administrator name: ").strip()
    if len(name) < 2 or len(name) > 120:
        raise SystemExit("Administrator name must be between 2 and 120 characters")
    password = getpass.getpass("Password (at least 10 characters): ")
    if len(password) < 10:
        raise SystemExit("Password must be at least 10 characters")
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == email)):
            raise SystemExit("That email is already registered")
        admin = User(
            name=name,
            email=email,
            password_hash=password_hash.hash(password),
            role=Role.admin,
            email_verified=True,
        )
        db.add(admin)
        try:
            db.flush()
            record_audit(
                db,
                "admin.cli_created",
                actor=None,
                target_type="user",
                target_id=admin.id,
                detail="Initial admin created via CLI",
                commit=True,
            )
        except IntegrityError as exc:
            db.rollback()
            raise SystemExit("That email is already registered") from exc
    print("Administrator created. Sign in through the app.")


if __name__ == "__main__":
    main()
