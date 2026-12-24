"""Private workspaces.

The live demo is public, so every browser gets its own workspace: a random
token in an HttpOnly cookie. Only a SHA-256 hash of that token is stored in
the database, and every row (profile, workouts, weigh-ins, favourites) is
tied to it. Visitors can never see or change each other's data.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlmodel import Session, col, delete, select, update

from .database import engine, get_session
from .models import Favorite, Profile, WeightEntry, Workout, Workspace

COOKIE = "fithelper_workspace"
COOKIE_MAX_AGE = 60 * 60 * 24 * 365  # one year
INACTIVE_DAYS = 60  # workspaces nobody used for this long are removed
OWNED = (Workout, WeightEntry, Profile, Favorite)


def owner_for(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def valid_token(token: str | None) -> bool:
    return bool(token) and 32 <= len(token) <= 64 and token.replace("-", "").replace("_", "").isalnum()


def new_token() -> str:
    return secrets.token_urlsafe(32)


# Rows without an owner are handed out once per start of the app (see claim_legacy_rows).
legacy = {"checked": False}


def get_owner(request: Request, session: Annotated[Session, Depends(get_session)]) -> str:
    """FastAPI dependency: the owner key of the current visitor (set by the middleware in main.py)."""
    owner = request.state.owner
    if not legacy["checked"]:
        legacy["checked"] = True
        claim_legacy_rows(session, owner)
    return owner


def touch(session: Session, owner: str) -> None:
    """Remember that a workspace is in use; called when something is saved."""
    now = datetime.now(UTC)
    workspace = session.get(Workspace, owner)
    if workspace is None:
        session.add(Workspace(id=owner, created_at=now, last_seen=now))
        prune(session, now)
    elif now - workspace.last_seen.replace(tzinfo=UTC) > timedelta(hours=1):
        workspace.last_seen = now
        session.add(workspace)


def claim_legacy_rows(session: Session, owner: str) -> None:
    """Rows without an owner (saved before workspaces existed, or added with
    `python -m app.import_v1` / `python -m app.seed`) go to the first browser
    that opens the app after a start: on a local install that is you."""
    if not any(session.exec(select(model).where(col(model.owner) == "").limit(1)).first() for model in OWNED):
        return
    for model in OWNED:
        session.exec(update(model).where(col(model.owner) == "").values(owner=owner))
    touch(session, owner)
    session.commit()


def prune(session: Session, now: datetime) -> None:
    cutoff = now - timedelta(days=INACTIVE_DAYS)
    stale = session.exec(select(Workspace.id).where(col(Workspace.last_seen) < cutoff)).all()
    if not stale:
        return
    for model in OWNED:
        session.exec(delete(model).where(col(model.owner).in_(stale)))
    session.exec(delete(Workspace).where(col(Workspace.id).in_(stale)))


def ensure_tables_have_owner() -> None:
    """Older local databases have no owner column yet: add it (existing rows get "")."""
    if not str(engine.url).startswith("sqlite"):
        return
    with engine.begin() as connection:
        for model in (Workout, WeightEntry, Profile):
            table = model.__tablename__
            columns = {row[1] for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")')}
            if columns and "owner" not in columns:
                connection.exec_driver_sql(f"ALTER TABLE \"{table}\" ADD COLUMN owner VARCHAR NOT NULL DEFAULT ''")
                connection.exec_driver_sql(f'CREATE INDEX IF NOT EXISTS "ix_{table}_owner" ON "{table}" (owner)')
