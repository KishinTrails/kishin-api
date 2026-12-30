"""
Reading and writing a workout routine as a local JSON file.

Routines are personal data: they live in a local file, outside the
repositories, and ``kishin routine import`` stores them in the game database.
The format::

    {
      "name": "Example Routine",
      "completes": "CROSS_TRAINING",
      "exercises": [
        {"name": "Example Press", "load": "WEIGHTED", "per_dumbbell": true, "rest_sec": 90,
         "sets": [{"reps": 10, "weight_kg": 20}, {"reps": 8, "weight_kg": 22.5}]},
        {"name": "Example Row", "load": "WEIGHTED", "one_sided": true, "rest_sec": 90,
         "sets": [{"reps": 10, "weight_kg": 15}]},
        {"name": "Example Pull-up", "load": "ASSISTED", "rest_sec": 120,
         "sets": [{"reps": 8, "weight_kg": -20}]},
        {"name": "Example Plank", "load": "BODYWEIGHT", "rest_sec": 60,
         "sets": [{"seconds": 45}]}
      ]
    }

``completes`` is ``CROSS_TRAINING``, ``LEG_DAY`` or null. ``rest_sec`` is
required. A set has exactly one of ``reps`` and ``seconds``, the same one in
every set of an exercise. ``weight_kg`` is negative for assistance and absent
for a bodyweight exercise. ``per_dumbbell`` and ``one_sided`` default to false.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from kishin_trails.exercise_groups import GroupExercise
from kishin_trails.training_types import STRENGTH_TYPES, TrainingType
from kishin_trails.workout import (
    Exercise,
    ReplacedExercise,
    Routine,
    RoutineExercise,
    RoutineSet,
    Target,
    WorkoutExercise,
    weightProblem,
)
from kishin_trails.workout_types import LoadType, MeasureType


class RoutineFileError(ValueError):
    """A routine file that cannot be stored, with one message per problem."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class SetIn(BaseModel):
    """One set in the file."""

    model_config = ConfigDict(extra="forbid")

    reps: int | None = Field(default=None, gt=0)
    seconds: int | None = Field(default=None, gt=0)
    weight_kg: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check(self) -> SetIn:
        if (self.reps is None) == (self.seconds is None):
            raise ValueError("a set needs exactly one of reps and seconds")
        return self

    @property
    def amount(self) -> int:
        """The repetitions or the seconds."""
        amount = self.reps if self.reps is not None else self.seconds
        assert amount is not None  # checked by _check
        return amount


class ExerciseIn(BaseModel):
    """One exercise in the file."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    load: LoadType
    rest_sec: int = Field(gt=0)
    per_dumbbell: bool = False
    one_sided: bool = False
    sets: list[SetIn] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> ExerciseIn:
        if len({item.reps is None for item in self.sets}) > 1:
            raise ValueError("every set of an exercise uses reps, or every set uses seconds")
        for item in self.sets:
            problem = weightProblem(self.load, item.weight_kg)
            if problem is not None:
                raise ValueError(problem)
        if self.per_dumbbell and self.load is not LoadType.WEIGHTED:
            raise ValueError("per_dumbbell is for a WEIGHTED exercise")
        return self

    @property
    def measure(self) -> MeasureType:
        """REPS or SECONDS, from the sets."""
        return MeasureType.REPS if self.sets[0].reps is not None else MeasureType.SECONDS


class RoutineIn(BaseModel):
    """The whole file."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    completes: TrainingType | None = None
    exercises: list[ExerciseIn] = Field(min_length=1)

    @field_validator("completes")
    @classmethod
    def _checkCompletes(cls, value: TrainingType | None) -> TrainingType | None:
        if value is not None and value not in STRENGTH_TYPES:
            raise ValueError("completes must be CROSS_TRAINING, LEG_DAY or null")
        return value

    @model_validator(mode="after")
    def _checkNames(self) -> RoutineIn:
        names = [exercise.name for exercise in self.exercises]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"exercises listed twice: {', '.join(repeated)}")
        return self


def readJson(path: Path) -> object:
    """Decodes a JSON file.

    Raises:
        RoutineFileError: when the file cannot be read or is not JSON.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise RoutineFileError([f"cannot read {path}: {error.strerror}"]) from error
    except json.JSONDecodeError as error:
        raise RoutineFileError([f"{path} is not JSON: {error.msg} at line {error.lineno}"]) from error


def checkData[Model: BaseModel](model: type[Model], data: object) -> Model:
    """Checks decoded JSON.

    Raises:
        RoutineFileError: when it does not follow the format.
    """
    try:
        return model.model_validate(data)
    except ValidationError as error:
        raise RoutineFileError(
            [f"{'.'.join(str(part) for part in item['loc']) or '(file)'}: {item['msg']}" for item in error.errors()]
        ) from error


def readRoutineFile(path: Path) -> RoutineIn:
    """Reads and checks a routine file.

    Raises:
        RoutineFileError: when the file cannot be read, is not JSON, or does not follow the format.
    """
    return parseRoutine(readJson(path))


def parseRoutine(data: object) -> RoutineIn:
    """Checks decoded JSON.

    Raises:
        RoutineFileError: when it does not follow the format.
    """
    return checkData(RoutineIn, data)


def deleteUnusedExercises(session: Session) -> None:
    """Deletes the exercises that no routine, no group and no workout uses."""
    used = set(session.scalars(select(RoutineExercise.exercise_id)))
    used |= set(session.scalars(select(GroupExercise.exercise_id)))
    used |= set(session.scalars(select(WorkoutExercise.exercise_id)))
    used |= set(session.scalars(select(ReplacedExercise.exercise_id)))
    for exercise in session.scalars(select(Exercise)):
        if exercise.id not in used:
            session.delete(exercise)
    session.flush()


def storeExercise(session: Session, item: ExerciseIn) -> Exercise:
    """The exercise of that name, added when it is new.

    Raises:
        RoutineFileError: when it exists with other properties: the results already recorded are read with them.
    """
    wanted: dict[str, Any] = {
        "measure": item.measure,
        "load": item.load,
        "per_dumbbell": item.per_dumbbell,
        "one_sided": item.one_sided,
    }
    exercise = session.scalar(select(Exercise).where(Exercise.name == item.name))
    if exercise is None:
        exercise = Exercise(name=item.name, **wanted)
        session.add(exercise)
        return exercise
    different = [name for name, value in wanted.items() if getattr(exercise, name) != value]
    if different:
        raise RoutineFileError(
            [f"exercise {item.name!r} exists with another {', '.join(different)}; give this one another name"]
        )
    return exercise


def storeRoutine(session: Session, routineIn: RoutineIn, replace: bool = False) -> Routine:
    """Stores a routine, without committing.

    An exercise already in the database is reused by its name. Its measure, load
    and other properties then have to be those of the file, because the results
    already recorded are read with them.

    Args:
        session: The database session.
        routineIn: The checked file.
        replace: Whether a routine of the same name takes the file's exercises and targets.

    Raises:
        RoutineFileError: when the name is taken and ``replace`` is False, or an exercise differs.
    """
    routine = session.scalar(select(Routine).where(Routine.name == routineIn.name))
    if routine is None:
        routine = Routine(name=routineIn.name)
        session.add(routine)
    elif not replace:
        raise RoutineFileError([f"a routine named {routineIn.name!r} exists; --replace takes the file's targets"])
    else:
        routine.exercises.clear()
        session.flush()
        deleteUnusedExercises(session)
    routine.training_type = routineIn.completes

    problems = []
    for position, item in enumerate(routineIn.exercises, start=1):
        try:
            exercise = storeExercise(session, item)
        except RoutineFileError as error:
            problems.extend(error.problems)
            continue
        routine.exercises.append(
            RoutineExercise(
                position=position,
                exercise=exercise,
                rest_sec=item.rest_sec,
                sets=[
                    RoutineSet(set_number=number, target_amount=target.amount, target_weight_kg=target.weight_kg)
                    for number, target in enumerate(item.sets, start=1)
                ],
            )
        )
    if problems:
        raise RoutineFileError(problems)
    session.flush()
    return routine


def exerciseData(exercise: Exercise, restSec: int, targets: list[Target]) -> dict[str, Any]:
    """An exercise with its rest time and targets, in the file format."""
    amountName = "reps" if exercise.measure is MeasureType.REPS else "seconds"
    entry: dict[str, Any] = {"name": exercise.name, "load": exercise.load.value}
    if exercise.per_dumbbell:
        entry["per_dumbbell"] = True
    if exercise.one_sided:
        entry["one_sided"] = True
    entry["rest_sec"] = restSec
    entry["sets"] = [
        {amountName: amount} | ({"weight_kg": weight} if weight is not None else {}) for amount, weight in targets
    ]
    return entry


def routineData(routine: Routine) -> dict[str, Any]:
    """A stored routine with its current targets, in the file format."""
    exercises = [
        exerciseData(
            item.exercise, item.rest_sec, [(target.target_amount, target.target_weight_kg) for target in item.sets]
        ) for item in routine.exercises
    ]
    return {
        "name": routine.name,
        "completes": routine.training_type.value if routine.training_type is not None else None,
        "exercises": exercises,
    }
