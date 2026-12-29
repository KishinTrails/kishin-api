"""
SQLAlchemy models for strength workouts, and the rules that raise their targets.

An Exercise says how a movement is measured and loaded. A Routine is an ordered
list of exercises, each with a rest time and its sets; it can name the training
type a workout completes. A Workout is one session of a routine. Starting it
copies the routine's exercises and targets, so a later change of the routine
leaves the workout as it was.

``raiseTargets`` applies the progression: a set whose volume beats the target
becomes the routine's next target.

``main.py`` and ``kishin db init`` register these tables on ``Base.metadata``.
The enums are in ``workout_types.py``.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from kishin_trails.database import Base
from kishin_trails.training_types import TrainingType
from kishin_trails.workout_types import LoadType, MeasureType, SideType

#: Longest note on an exercise of a workout.
MAX_NOTE_LENGTH = 200

#: Two volumes closer than this are equal: 0.1 kg steps are not exact in binary.
VOLUME_TOLERANCE = 1e-6

#: Most repetitions of a set from which a one-repetition maximum is estimated.
MAX_ONE_REP_AMOUNT = 12


class Exercise(Base):
    """One movement, shared by the routines and workouts that use it.

    Attributes:
        id: Primary key.
        name: Unique name.
        measure: Whether a set counts repetitions or seconds.
        load: WEIGHTED, BODYWEIGHT or ASSISTED.
        per_dumbbell: Whether the weight entered is that of one dumbbell of a pair.
        one_sided: Whether left and right are done, and entered, separately.
    """

    __tablename__ = "exercises"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    measure: Mapped[MeasureType] = mapped_column(Enum(MeasureType, native_enum=False), nullable=False)
    load: Mapped[LoadType] = mapped_column(Enum(LoadType, native_enum=False), nullable=False)
    per_dumbbell: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    one_sided: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Routine(Base):
    """An ordered list of exercises.

    Attributes:
        id: Primary key.
        name: Unique name.
        training_type: The plan training a workout of this routine completes, or None.
        exercises: Ordered exercises.
    """

    __tablename__ = "routines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    training_type: Mapped[TrainingType | None] = mapped_column(Enum(TrainingType, native_enum=False))

    exercises: Mapped[list[RoutineExercise]] = relationship(
        "RoutineExercise",
        back_populates="routine",
        cascade="all, delete-orphan",
        order_by="RoutineExercise.position",
    )


class RoutineExercise(Base):
    """One exercise of a routine.

    Attributes:
        id: Primary key.
        routine_id: Parent routine.
        position: Order within the routine (1-indexed).
        exercise_id: The exercise.
        rest_sec: Rest after each set, in seconds.
        sets: Ordered sets.
    """

    __tablename__ = "routine_exercises"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    routine_id: Mapped[int] = mapped_column(Integer, ForeignKey("routines.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    exercise_id: Mapped[int] = mapped_column(Integer, ForeignKey("exercises.id"), nullable=False, index=True)
    rest_sec: Mapped[int] = mapped_column(Integer, nullable=False)

    routine: Mapped[Routine] = relationship("Routine", back_populates="exercises")
    exercise: Mapped[Exercise] = relationship("Exercise")
    sets: Mapped[list[RoutineSet]] = relationship(
        "RoutineSet",
        back_populates="routine_exercise",
        cascade="all, delete-orphan",
        order_by="RoutineSet.set_number",
    )

    __table_args__ = (
        UniqueConstraint("routine_id", "position", name="uix_routine_exercise_position"),
        UniqueConstraint("routine_id", "exercise_id", name="uix_routine_exercise"),
        CheckConstraint("rest_sec > 0", name="ck_routine_exercise_rest"),
    )


class RoutineSet(Base):
    """The current target of one set. Both sides of a one-sided exercise share it.

    Attributes:
        id: Primary key.
        routine_exercise_id: Parent exercise of the routine.
        set_number: Order within the exercise (1-indexed).
        target_amount: Repetitions or seconds, as the exercise's measure says.
        target_weight_kg: Weight; negative for assistance, None for a bodyweight exercise.
    """

    __tablename__ = "routine_sets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    routine_exercise_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("routine_exercises.id"), nullable=False, index=True
    )
    set_number: Mapped[int] = mapped_column(Integer, nullable=False)
    target_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    target_weight_kg: Mapped[float | None] = mapped_column(Float)

    routine_exercise: Mapped[RoutineExercise] = relationship("RoutineExercise", back_populates="sets")

    __table_args__ = (
        UniqueConstraint("routine_exercise_id", "set_number", name="uix_routine_set_number"),
        CheckConstraint("target_amount > 0", name="ck_routine_set_amount"),
    )


class Workout(Base):
    """One session of a routine.

    Attributes:
        id: Primary key.
        routine_id: The routine, or None once it is deleted.
        routine_name: The routine's name when the workout started.
        training_id: The plan training it counts for, or None. Cleared when the plan is deleted.
        started_at: Start (UTC).
        finished_at: End (UTC), or None while the workout is open.
        body_weight_kg: The latest Withings weight when the workout started, or None.
        exercises: Ordered exercises.
    """

    __tablename__ = "workouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    routine_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("routines.id", ondelete="SET NULL"), index=True)
    routine_name: Mapped[str] = mapped_column(String, nullable=False)
    training_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("trainings.id", ondelete="SET NULL"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    body_weight_kg: Mapped[float | None] = mapped_column(Float)

    exercises: Mapped[list[WorkoutExercise]] = relationship(
        "WorkoutExercise",
        back_populates="workout",
        cascade="all, delete-orphan",
        order_by="WorkoutExercise.position",
    )


class WorkoutExercise(Base):
    """One exercise of a workout.

    Attributes:
        id: Primary key.
        workout_id: Parent workout.
        position: Order within the workout (1-indexed).
        exercise_id: The exercise.
        rest_sec: Rest after each set, in seconds.
        note: Short note by the player, or None.
        sets: Ordered sets; left before right for a one-sided exercise.
    """

    __tablename__ = "workout_exercises"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workout_id: Mapped[int] = mapped_column(Integer, ForeignKey("workouts.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    exercise_id: Mapped[int] = mapped_column(Integer, ForeignKey("exercises.id"), nullable=False, index=True)
    rest_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(String(MAX_NOTE_LENGTH))

    workout: Mapped[Workout] = relationship("Workout", back_populates="exercises")
    exercise: Mapped[Exercise] = relationship("Exercise")
    sets: Mapped[list[WorkoutSet]] = relationship(
        "WorkoutSet",
        back_populates="workout_exercise",
        cascade="all, delete-orphan",
        order_by=lambda: [WorkoutSet.set_number, WorkoutSet.side],
    )

    __table_args__ = (UniqueConstraint("workout_id", "position", name="uix_workout_exercise_position"),)


class WorkoutSet(Base):
    """One set of a workout: its target when the workout started, and its result.

    Attributes:
        id: Primary key.
        workout_exercise_id: Parent exercise of the workout.
        routine_set_id: The routine's set it was copied from; None for a set added during the workout, or
            once the routine's set is deleted.
        set_number: Order within the exercise (1-indexed).
        side: LEFT or RIGHT for a one-sided exercise, BOTH otherwise.
        target_amount: Target repetitions or seconds.
        target_weight_kg: Target weight, as in RoutineSet.
        amount: Repetitions or seconds done, or None when not entered.
        weight_kg: Weight used, or None when not entered.
        skip: The mark of a skipped set, or None. A skipped set has no result.
    """

    __tablename__ = "workout_sets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workout_exercise_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workout_exercises.id"), nullable=False, index=True
    )
    routine_set_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("routine_sets.id", ondelete="SET NULL"), index=True
    )
    set_number: Mapped[int] = mapped_column(Integer, nullable=False)
    side: Mapped[SideType] = mapped_column(Enum(SideType, native_enum=False), nullable=False)
    target_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    target_weight_kg: Mapped[float | None] = mapped_column(Float)
    amount: Mapped[int | None] = mapped_column(Integer)
    weight_kg: Mapped[float | None] = mapped_column(Float)

    workout_exercise: Mapped[WorkoutExercise] = relationship("WorkoutExercise", back_populates="sets")
    skip: Mapped[SkippedSet | None] = relationship("SkippedSet", cascade="all, delete-orphan", lazy="joined")

    __table_args__ = (
        UniqueConstraint("workout_exercise_id", "set_number", "side", name="uix_workout_set"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="ck_workout_set_amount"),
    )

    @property
    def skipped(self) -> bool:
        """Whether the player chose not to do the set."""
        return self.skip is not None

    def setSkipped(self, skipped: bool) -> None:
        """Marks the set as skipped, which clears its result, or removes the mark."""
        if skipped:
            self.amount = None
            self.weight_kg = None
            self.skip = self.skip or SkippedSet()
        else:
            self.skip = None


class SkippedSet(Base):
    """Marks a set of a workout as skipped, unlike a set that is only not entered.

    Attributes:
        workout_set_id: The set.
    """

    __tablename__ = "skipped_sets"

    workout_set_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workout_sets.id", ondelete="CASCADE"), primary_key=True
    )


def weightProblem(load: LoadType, weightKg: float | None) -> str | None:
    """Why a weight does not fit a kind of load, or None when it does."""
    if load is LoadType.BODYWEIGHT:
        return None if weightKg is None else "A bodyweight exercise takes no weight."
    if weightKg is None:
        return "A weight is needed."
    if load is LoadType.WEIGHTED and weightKg < 0:
        return "The weight cannot be negative."
    if load is LoadType.ASSISTED and weightKg > 0:
        return "Assistance is a negative weight."
    return None


def _loadKg(exercise: Exercise, weightKg: float | None, bodyWeightKg: float | None) -> float | None:
    """The weight entered, or body weight minus the assistance. None when a number is missing or it has no weight."""
    if exercise.load is LoadType.BODYWEIGHT or weightKg is None:
        return None
    if exercise.load is LoadType.WEIGHTED:
        return weightKg
    return None if bodyWeightKg is None else bodyWeightKg + weightKg


def setVolume(
    exercise: Exercise, amount: int | None, weightKg: float | None, bodyWeightKg: float | None
) -> float | None:
    """What a set is compared by.

    - BODYWEIGHT: the repetitions or seconds.
    - WEIGHTED: repetitions or seconds, times the weight; twice the weight entered for a pair of dumbbells.
    - ASSISTED: repetitions or seconds, times body weight minus the assistance.

    Returns:
        The volume, or None when a number it needs is missing.
    """
    if amount is None:
        return None
    if exercise.load is LoadType.BODYWEIGHT:
        return float(amount)
    loadKg = _loadKg(exercise, weightKg, bodyWeightKg)
    if loadKg is None:
        return None
    return amount * loadKg * (2 if exercise.per_dumbbell else 1)


def oneRepMax(
    exercise: Exercise, amount: int | None, weightKg: float | None, bodyWeightKg: float | None
) -> float | None:
    """The estimated weight the player could lift once: Epley's formula, weight × (1 + repetitions / 30).

    One repetition gives its own weight. The result is that of one dumbbell for
    a pair, and includes the body weight for an assisted exercise.

    Returns:
        The estimate in kg, or None for a set without weight, a timed set, a set
        with a number missing, or one of more than MAX_ONE_REP_AMOUNT repetitions.
    """
    loadKg = _loadKg(exercise, weightKg, bodyWeightKg)
    if exercise.measure is not MeasureType.REPS or loadKg is None or amount is None:
        return None
    if not 1 <= amount <= MAX_ONE_REP_AMOUNT:
        return None
    return loadKg if amount == 1 else loadKg * (1 + amount / 30)


def totalWeight(workout: Workout) -> float:
    """The kilograms lifted in a workout: repetitions × weight, added over its sets.

    Timed and bodyweight exercises, and sets with a number missing, add nothing.
    """
    return sum(
        setVolume(item.exercise, workoutSet.amount, workoutSet.weight_kg, workout.body_weight_kg) or 0
        for item in workout.exercises
        if item.exercise.measure is MeasureType.REPS and item.exercise.load is not LoadType.BODYWEIGHT
        for workoutSet in item.sets
    )


def _sides(exercise: Exercise) -> tuple[SideType, ...]:
    """The sides on which each set of the exercise is entered."""
    return (SideType.LEFT, SideType.RIGHT) if exercise.one_sided else (SideType.BOTH,)


def addSet(item: WorkoutExercise) -> list[WorkoutSet]:
    """Adds a set after the last one of the exercise, with the same target.

    It is not linked to the routine, so its result never changes a target.

    Returns:
        The new set, one per side for a one-sided exercise.
    """
    last = item.sets[-1]
    added = [
        WorkoutSet(
            set_number=last.set_number + 1,
            side=side,
            target_amount=last.target_amount,
            target_weight_kg=last.target_weight_kg,
        ) for side in _sides(item.exercise)
    ]
    item.sets.extend(added)
    return added


def startWorkout(routine: Routine, startedAt: datetime, bodyWeightKg: float | None, trainingId: int | None) -> Workout:
    """An unsaved Workout with the routine's exercises and current targets."""
    workout = Workout(
        routine_id=routine.id,
        routine_name=routine.name,
        training_id=trainingId,
        started_at=startedAt,
        body_weight_kg=bodyWeightKg,
    )
    for item in routine.exercises:
        workout.exercises.append(
            WorkoutExercise(
                position=item.position,
                exercise_id=item.exercise_id,
                rest_sec=item.rest_sec,
                sets=[
                    WorkoutSet(
                        routine_set_id=target.id,
                        set_number=target.set_number,
                        side=side,
                        target_amount=target.target_amount,
                        target_weight_kg=target.target_weight_kg,
                    ) for target in item.sets for side in _sides(item.exercise)
                ],
            )
        )
    return workout


def raiseTargets(workout: Workout, routine: Routine) -> int:
    """Makes each set that beats the routine's target the next target.

    The comparison is with the routine's target as it is now, so a target raised
    or edited since the workout started is never lowered here. For a one-sided
    exercise the side with the lower volume is compared; a side without a result
    leaves the target as it is.

    Returns:
        The number of targets raised.
    """
    targets = {target.id: target for item in routine.exercises for target in item.sets}
    raised = 0
    for item in workout.exercises:
        done: dict[int, list[WorkoutSet]] = {}
        for workoutSet in item.sets:
            if workoutSet.routine_set_id is not None:
                done.setdefault(workoutSet.routine_set_id, []).append(workoutSet)

        for routineSetId, sides in done.items():
            target = targets.get(routineSetId)
            if target is None:
                continue
            volumes = [setVolume(item.exercise, side.amount, side.weight_kg, workout.body_weight_kg) for side in sides]
            known = [(volume, side) for volume, side in zip(volumes, sides) if volume is not None]
            current = setVolume(
                item.exercise, target.target_amount, target.target_weight_kg, workout.body_weight_kg
            )
            if len(known) != len(sides) or current is None:
                continue
            volume, weakest = min(known, key=lambda pair: pair[0])
            if volume > current + VOLUME_TOLERANCE and weakest.amount:
                target.target_amount = weakest.amount
                target.target_weight_kg = weakest.weight_kg
                raised += 1
    return raised
