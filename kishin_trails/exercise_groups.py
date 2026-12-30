"""
Groups of exercises that can replace each other, and the replacement itself.

Every exercise of a group targets the same muscles. An exercise belongs to one
group at most. Groups are imported with ``kishin exercises import``
(``group_file.py``).

A replacement gets the results of the last finished workout that had the
exercise as targets. The group's own sets are used when it was never done.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from kishin_trails.database import Base
from kishin_trails.workout import (
    Exercise,
    ReplacedExercise,
    RoutineExercise,
    Target,
    Workout,
    WorkoutExercise,
    WorkoutSet,
    fitTargets,
    resultTargets,
    sidesOf,
)


class ExerciseGroup(Base):
    """Exercises that can replace each other.

    Attributes:
        id: Primary key.
        name: Unique name.
        muscles: The muscles every exercise of the group targets.
        exercises: Ordered exercises.
    """

    __tablename__ = "exercise_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    muscles: Mapped[list[str]] = mapped_column(JSON, nullable=False)

    exercises: Mapped[list[GroupExercise]] = relationship(
        "GroupExercise", cascade="all, delete-orphan", order_by="GroupExercise.position"
    )


class GroupExercise(Base):
    """One exercise of a group.

    Attributes:
        id: Primary key.
        group_id: Parent group.
        position: Order within the group (1-indexed).
        exercise_id: The exercise.
        rest_sec: Rest after each set, in seconds; None for an exercise listed by its name only.
        targets: The starting sets, one ``[amount, weight]`` each; empty for an exercise listed by its name only.
    """

    __tablename__ = "group_exercises"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(Integer, ForeignKey("exercise_groups.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    exercise_id: Mapped[int] = mapped_column(Integer, ForeignKey("exercises.id"), nullable=False, unique=True)
    rest_sec: Mapped[int | None] = mapped_column(Integer)
    targets: Mapped[list[Target]] = mapped_column(JSON, nullable=False)

    exercise: Mapped[Exercise] = relationship("Exercise")

    __table_args__ = (UniqueConstraint("group_id", "position", name="uix_group_exercise_position"),)


@dataclass(frozen=True)
class Alternative:
    """An exercise that can take a place in an open workout, with what it would have there."""

    exercise: Exercise
    restSec: int
    targets: list[Target]
    lastDate: datetime | None
    #: Whether it is the routine's own exercise, replaced earlier in the workout.
    original: bool = False


def _lastDone(session: Session, exerciseId: int) -> WorkoutExercise | None:
    """The exercise in the last finished workout that has a complete set of it."""
    items = session.scalars(
        select(WorkoutExercise)
        .join(WorkoutExercise.workout)
        .where(
            WorkoutExercise.exercise_id == exerciseId,
            Workout.finished_at.is_not(None),
            WorkoutExercise.sets.any(WorkoutSet.amount.is_not(None)),
        )
        .order_by(Workout.id.desc())
    )
    return next((item for item in items if resultTargets(item)), None)


def _alternative(session: Session, member: GroupExercise, count: int) -> Alternative | None:
    """An exercise of the group with ``count`` sets.

    One listed by its name only takes what the group does not say from a routine
    that has it, or from the last time it was done. None when neither exists.
    """
    last = _lastDone(session, member.exercise_id)
    routineExercise = session.scalar(
        select(RoutineExercise)
        .where(RoutineExercise.exercise_id == member.exercise_id)
        .order_by(RoutineExercise.id)
        .limit(1)
    )
    restSec, targets = member.rest_sec, member.targets
    if restSec is None and routineExercise is not None:
        restSec = routineExercise.rest_sec
        targets = [(item.target_amount, item.target_weight_kg) for item in routineExercise.sets]
    if last is not None:
        restSec = restSec or last.rest_sec
        targets = resultTargets(last)
    if restSec is None:
        return None
    return Alternative(
        exercise=member.exercise,
        restSec=restSec,
        targets=fitTargets(targets, count),
        lastDate=last.workout.started_at if last is not None else None,
    )


def alternatives(session: Session, item: WorkoutExercise) -> tuple[ExerciseGroup | None, list[Alternative]]:
    """What can take the place of an exercise in its workout.

    Returns:
        The group of the routine's exercise, or None, and its exercises that are
        not in the workout. After a replacement, the routine's exercise is the
        first one, with the targets it had.
    """
    count = item.sets[-1].set_number
    present = {other.exercise_id for other in item.workout.exercises}
    originalId = item.replaced.exercise_id if item.replaced is not None else item.exercise_id
    found = []
    if item.replaced is not None and originalId not in present:
        last = _lastDone(session, originalId)
        found.append(
            Alternative(
                exercise=item.replaced.exercise,
                restSec=item.replaced.rest_sec,
                targets=fitTargets(item.replaced.targets, count),
                lastDate=last.workout.started_at if last is not None else None,
                original=True,
            )
        )
    group = session.scalar(
        select(ExerciseGroup).join(ExerciseGroup.exercises).where(GroupExercise.exercise_id == originalId)
    )
    for member in group.exercises if group is not None else []:
        if member.exercise_id == originalId or member.exercise_id in present:
            continue
        alternative = _alternative(session, member, count)
        if alternative is not None:
            found.append(alternative)
    return group, found


def hasNumbers(item: WorkoutExercise) -> bool:
    """Whether a number of the exercise is entered."""
    return any(workoutSet.amount is not None or workoutSet.weight_kg is not None for workoutSet in item.sets)


def replaceExercise(session: Session, item: WorkoutExercise, alternative: Alternative) -> None:
    """Puts an alternative in the place of an exercise, without committing.

    The number of sets and the note stay. The sets are new ones, so skipped
    sets are to do again.
    """
    if alternative.original:
        item.replaced = None
    elif item.replaced is None:
        bySet = {workoutSet.set_number: workoutSet for workoutSet in item.sets}
        item.replaced = ReplacedExercise(
            exercise_id=item.exercise_id,
            rest_sec=item.rest_sec,
            targets=[(workoutSet.target_amount, workoutSet.target_weight_kg) for workoutSet in bySet.values()],
        )
    item.exercise = alternative.exercise
    item.rest_sec = alternative.restSec
    item.sets.clear()
    session.flush()  # the numbers of the old sets have to be free before the new ones are stored
    item.sets.extend(
        WorkoutSet(set_number=number, side=side, target_amount=amount, target_weight_kg=weight)
        for number, (amount, weight) in enumerate(alternative.targets, start=1)
        for side in sidesOf(alternative.exercise)
    )
    session.flush()
