"""
Reading and writing the groups of exercises that can replace each other as a
local JSON file.

The file holds every group: ``kishin exercises import`` replaces the stored
ones. Like a routine file, it is personal data and stays outside the
repositories. The format::

    {
      "groups": [
        {
          "name": "Example Chest Presses",
          "muscles": ["chest", "triceps"],
          "exercises": [
            "Example Press",
            {"name": "Example Machine Press", "load": "WEIGHTED", "rest_sec": 90,
             "sets": [{"reps": 10, "weight_kg": 40}]}
          ]
        }
      ]
    }

An exercise that a routine has is listed by its name. Any other one is written
as in a routine file (``routine_file.py``); its sets are the targets of the
first time it is done. Every exercise of a group has to target the muscles of
the group, which is not checked here. An exercise belongs to one group at most.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from kishin_trails.exercise_groups import ExerciseGroup, GroupExercise
from kishin_trails.routine_file import (
    ExerciseIn,
    RoutineFileError,
    checkData,
    deleteUnusedExercises,
    exerciseData,
    readJson,
    storeExercise,
)
from kishin_trails.workout import Exercise

Text = Annotated[str, Field(min_length=1)]


class GroupIn(BaseModel):
    """One group in the file."""

    model_config = ConfigDict(extra="forbid")

    name: Text
    muscles: list[Text] = Field(min_length=1)
    exercises: list[Text | ExerciseIn] = Field(min_length=2)

    @property
    def names(self) -> list[str]:
        """The names of its exercises."""
        return [item if isinstance(item, str) else item.name for item in self.exercises]


class GroupsIn(BaseModel):
    """The whole file."""

    model_config = ConfigDict(extra="forbid")

    groups: list[GroupIn]

    @model_validator(mode="after")
    def _checkNames(self) -> GroupsIn:
        for what, names in (
            ("groups", [group.name for group in self.groups]),
            ("exercises", [name for group in self.groups for name in group.names]),
        ):
            repeated = sorted({name for name in names if names.count(name) > 1})
            if repeated:
                raise ValueError(f"{what} listed twice: {', '.join(repeated)}")
        return self


def readGroupFile(path: Path) -> GroupsIn:
    """Reads and checks a file of groups.

    Raises:
        RoutineFileError: when the file cannot be read, is not JSON, or does not follow the format.
    """
    return parseGroups(readJson(path))


def parseGroups(data: object) -> GroupsIn:
    """Checks decoded JSON.

    Raises:
        RoutineFileError: when it does not follow the format.
    """
    return checkData(GroupsIn, data)


def storeGroups(session: Session, groupsIn: GroupsIn) -> list[ExerciseGroup]:
    """Replaces the stored groups with those of the file, without committing. Workouts do not change.

    Raises:
        RoutineFileError: when an exercise listed by its name is not known, or one exists with other properties.
    """
    for group in session.scalars(select(ExerciseGroup)):
        session.delete(group)
    session.flush()
    deleteUnusedExercises(session)

    problems: list[str] = []
    groups = []
    for groupIn in groupsIn.groups:
        group = ExerciseGroup(name=groupIn.name, muscles=groupIn.muscles)
        for position, item in enumerate(groupIn.exercises, start=1):
            if isinstance(item, str):
                exercise = session.scalar(select(Exercise).where(Exercise.name == item))
                if exercise is None:
                    problems.append(f"exercise {item!r} is in no routine; write its load, rest_sec and sets")
                    continue
                group.exercises.append(GroupExercise(position=position, exercise=exercise, rest_sec=None, targets=[]))
                continue
            try:
                exercise = storeExercise(session, item)
            except RoutineFileError as error:
                problems.extend(error.problems)
                continue
            group.exercises.append(
                GroupExercise(
                    position=position,
                    exercise=exercise,
                    rest_sec=item.rest_sec,
                    targets=[(target.amount, target.weight_kg) for target in item.sets],
                )
            )
        groups.append(group)
    if problems:
        raise RoutineFileError(problems)
    session.add_all(groups)
    session.flush()
    return groups


def groupsData(groups: list[ExerciseGroup]) -> dict[str, Any]:
    """The stored groups, in the file format."""
    return {
        "groups": [
            {
                "name": group.name,
                "muscles": group.muscles,
                "exercises": [
                    item.exercise.name
                    if item.rest_sec is None else exerciseData(item.exercise, item.rest_sec, item.targets)
                    for item in group.exercises
                ],
            } for group in groups
        ]
    }
