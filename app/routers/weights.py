from fastapi import APIRouter, HTTPException, Response, status
from sqlmodel import col, func, select

from ..dependencies import OwnerDep, SessionDep
from ..models import WeightEntry
from ..schemas import WeightIn, WeightOut
from ..workspace import touch

router = APIRouter(prefix="/api/weights", tags=["weight"])

MAX_ENTRIES = 3000  # per workspace, so nobody can fill up the server


@router.get("", response_model=list[WeightOut])
def list_weights(session: SessionDep, owner: OwnerDep):
    query = select(WeightEntry).where(WeightEntry.owner == owner).order_by(col(WeightEntry.date).desc())
    return session.exec(query).all()


@router.post("", response_model=WeightOut, status_code=status.HTTP_201_CREATED)
def add_weight(data: WeightIn, session: SessionDep, owner: OwnerDep):
    touch(session, owner)
    # One weigh-in per day: a second one on the same day replaces the first.
    entry = session.exec(select(WeightEntry).where(WeightEntry.owner == owner, WeightEntry.date == data.date)).first()
    if entry:
        entry.weight_kg = data.weight_kg
    else:
        count = session.exec(select(func.count()).select_from(WeightEntry).where(WeightEntry.owner == owner)).one()
        if count >= MAX_ENTRIES:
            raise HTTPException(status.HTTP_409_CONFLICT, "Too many weigh-ins saved")
        entry = WeightEntry.model_validate(data, update={"owner": owner})
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_weight(entry_id: int, session: SessionDep, owner: OwnerDep):
    entry = session.get(WeightEntry, entry_id)
    if entry is None or entry.owner != owner:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Weight entry not found")
    session.delete(entry)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
