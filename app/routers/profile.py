from fastapi import APIRouter, HTTPException, status
from sqlmodel import Session, select

from ..dependencies import OwnerDep, SessionDep
from ..models import Profile
from ..schemas import ProfileIn, ProfileOut
from ..workspace import touch

router = APIRouter(prefix="/api/profile", tags=["profile"])


def get_profile(session: Session, owner: str) -> Profile | None:
    return session.exec(select(Profile).where(Profile.owner == owner)).first()


@router.get("", response_model=ProfileOut)
def read_profile(session: SessionDep, owner: OwnerDep):
    profile = get_profile(session, owner)
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No profile yet")
    return profile


@router.put("", response_model=ProfileOut)
def save_profile(data: ProfileIn, session: SessionDep, owner: OwnerDep):
    touch(session, owner)
    profile = get_profile(session, owner) or Profile(owner=owner, **data.model_dump())
    profile.sqlmodel_update(data.model_dump())
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile
