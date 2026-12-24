from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlmodel import Session, col, or_, select

from .. import fitness
from ..dependencies import OwnerDep, SessionDep
from ..library import youtube_url
from ..models import Equipment, Exercise, Favorite, Level, Muscle, Workout
from ..schemas import ExerciseOut, FavoriteIn, Steps, Tip
from ..workspace import touch

router = APIRouter(prefix="/api/exercises", tags=["exercises"])


def logged_stats(session: Session, owner: str) -> dict[str, tuple[int, float]]:
    """How often each exercise was logged and its best estimated 1RM, by lower-case name."""
    stats: dict[str, list] = defaultdict(lambda: [0, 0.0])
    for workout in session.exec(select(Workout).where(Workout.owner == owner)):
        entry = stats[workout.exercise.lower()]
        entry[0] += 1
        entry[1] = max(entry[1], fitness.estimated_one_rep_max(workout.weight_kg, workout.reps))
    return {name: (count, best) for name, (count, best) in stats.items()}


def favorites_of(session: Session, owner: str) -> set[str]:
    return set(session.exec(select(Favorite.slug).where(Favorite.owner == owner)))


def to_out(exercise: Exercise, stats: dict[str, tuple[int, float]], favorites: set[str]) -> ExerciseOut:
    count, best = stats.get(exercise.name.lower(), (0, 0.0))
    return ExerciseOut(
        slug=exercise.slug,
        name=exercise.name,
        name_nl=exercise.name_nl,
        muscle=exercise.muscle,
        secondary=[Muscle(m) for m in exercise.secondary.split(",") if m],
        equipment=exercise.equipment,
        level=exercise.level,
        unit=exercise.unit,
        demo=exercise.demo,
        steps=Steps(en=exercise.steps_en.splitlines(), nl=exercise.steps_nl.splitlines()),
        tip=Tip(en=exercise.tip_en, nl=exercise.tip_nl),
        favorite=exercise.slug in favorites,
        video_url=youtube_url(exercise.name),
        times_logged=count,
        best_e1rm=best or None,
    )


def get_exercise(slug: str, session: Session) -> Exercise:
    exercise = session.exec(select(Exercise).where(Exercise.slug == slug)).first()
    if exercise is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exercise not found")
    return exercise


@router.get("", response_model=list[ExerciseOut])
def list_exercises(
    session: SessionDep,
    owner: OwnerDep,
    muscle: Muscle | None = None,
    equipment: Equipment | None = None,
    level: Level | None = None,
    q: Annotated[str | None, Query(max_length=60)] = None,
    favorites: bool = False,
):
    """The exercise library. Every filter is optional; `q` searches English and Dutch names."""
    query = select(Exercise)
    if muscle:
        query = query.where(or_(Exercise.muscle == muscle, col(Exercise.secondary).contains(muscle.value)))
    if equipment:
        query = query.where(Exercise.equipment == equipment)
    if level:
        query = query.where(Exercise.level == level)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(or_(col(Exercise.name).ilike(pattern), col(Exercise.name_nl).ilike(pattern)))
    liked = favorites_of(session, owner)
    if favorites:
        query = query.where(col(Exercise.slug).in_(liked))
    stats = logged_stats(session, owner)
    return [to_out(exercise, stats, liked) for exercise in session.exec(query.order_by(col(Exercise.id)))]


@router.get("/{slug}", response_model=ExerciseOut)
def read_exercise(slug: str, session: SessionDep, owner: OwnerDep):
    return to_out(get_exercise(slug, session), logged_stats(session, owner), favorites_of(session, owner))


@router.put("/{slug}/favorite", response_model=ExerciseOut)
def set_favorite(slug: str, data: FavoriteIn, session: SessionDep, owner: OwnerDep):
    exercise = get_exercise(slug, session)
    touch(session, owner)
    existing = session.get(Favorite, (owner, slug))
    if data.favorite and existing is None:
        session.add(Favorite(owner=owner, slug=slug))
    elif not data.favorite and existing is not None:
        session.delete(existing)
    session.commit()
    return to_out(exercise, logged_stats(session, owner), favorites_of(session, owner))
