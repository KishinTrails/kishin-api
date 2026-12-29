"""
Tests for the progression rules in kishin_trails.workout.
"""

from __future__ import annotations

import datetime

import pytest

from kishin_trails.workout import (
    Exercise,
    Routine,
    RoutineExercise,
    RoutineSet,
    Workout,
    oneRepMax,
    raiseTargets,
    setVolume,
    startWorkout,
    weightProblem,
)
from kishin_trails.workout_types import LoadType, MeasureType, SideType

BODY_WEIGHT = 70.0


def _start(
    session, load: LoadType, amount: int, weight: float | None, oneSided: bool = False, bodyWeight=BODY_WEIGHT
) -> tuple[Routine, Workout]:
    """A stored routine of one exercise with one set, and a workout of it."""
    exercise = Exercise(name="Example", measure=MeasureType.REPS, load=load, one_sided=oneSided)
    routine = Routine(
        name="Example Routine",
        exercises=[
            RoutineExercise(
                position=1,
                exercise=exercise,
                rest_sec=60,
                sets=[RoutineSet(set_number=1, target_amount=amount, target_weight_kg=weight)],
            )
        ],
    )
    session.add(routine)
    session.flush()
    workout = startWorkout(routine, datetime.datetime(2026, 1, 5, 18), bodyWeight, None)
    session.add(workout)
    session.commit()
    return routine, workout


def _target(routine: Routine) -> tuple[int, float | None]:
    target = routine.exercises[0].sets[0]
    return target.target_amount, target.target_weight_kg


@pytest.mark.parametrize(
    ("load", "target", "result", "expected"),
    [
        (LoadType.WEIGHTED, (10, 20), (9, 22.5), (9, 22.5)),
        (LoadType.WEIGHTED, (10, 20), (7, 22.5), (10, 20)),
        (LoadType.WEIGHTED, (10, 20), (10, 20), (10, 20)),
        (LoadType.WEIGHTED, (10, 20), (14, 15), (14, 15)),
        (LoadType.WEIGHTED, (10, 20), (None, None), (10, 20)),
        (LoadType.WEIGHTED, (10, 20), (12, None), (10, 20)),
        (LoadType.WEIGHTED, (10, 20), (0, 50), (10, 20)),
        # Body weight 70: 8 x 50 = 400 against 8 x 55 = 440, 7 x 60 = 420 and 6 x 60 = 360.
        (LoadType.ASSISTED, (8, -20), (8, -15), (8, -15)),
        (LoadType.ASSISTED, (8, -20), (7, -10), (7, -10)),
        (LoadType.ASSISTED, (8, -20), (6, -10), (8, -20)),
        (LoadType.ASSISTED, (8, -20), (8, 0), (8, 0)),
        (LoadType.BODYWEIGHT, (45, None), (50, None), (50, None)),
        (LoadType.BODYWEIGHT, (45, None), (45, None), (45, None)),
        (LoadType.BODYWEIGHT, (45, None), (30, None), (45, None)),
    ],
)
def test_progression(db_session, load, target, result, expected):
    routine, workout = _start(db_session, load, *target)
    done = workout.exercises[0].sets[0]
    done.amount, done.weight_kg = result
    raised = raiseTargets(workout, routine)
    assert _target(routine) == expected
    assert raised == (expected != target)


def test_assisted_without_body_weight_keeps_the_target(db_session):
    routine, workout = _start(db_session, LoadType.ASSISTED, 8, -20, bodyWeight=None)
    workout.exercises[0].sets[0].amount = 12
    workout.exercises[0].sets[0].weight_kg = -10
    assert raiseTargets(workout, routine) == 0
    assert _target(routine) == (8, -20)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ((12, 20), (11, 20), (11, 20)),
        ((12, 20), (9, 20), (10, 20)),
        ((12, 20), (None, None), (10, 20)),
    ],
)
def test_one_sided_compares_the_lower_volume(db_session, left, right, expected):
    routine, workout = _start(db_session, LoadType.WEIGHTED, 10, 20, oneSided=True)
    sets = workout.exercises[0].sets
    assert [item.side for item in sets] == [SideType.LEFT, SideType.RIGHT]
    (sets[0].amount, sets[0].weight_kg), (sets[1].amount, sets[1].weight_kg) = left, right
    raiseTargets(workout, routine)
    assert _target(routine) == expected


def test_a_target_raised_meanwhile_is_not_lowered(db_session):
    routine, workout = _start(db_session, LoadType.WEIGHTED, 10, 20)
    routine.exercises[0].sets[0].target_weight_kg = 30
    workout.exercises[0].sets[0].amount = 10
    workout.exercises[0].sets[0].weight_kg = 25
    assert raiseTargets(workout, routine) == 0
    assert _target(routine) == (10, 30)


def _exercise(load: LoadType, measure=MeasureType.REPS, perDumbbell: bool = False) -> Exercise:
    return Exercise(name="Example", measure=measure, load=load, per_dumbbell=perDumbbell, one_sided=False)


def test_volume_of_a_set():
    weighted, assisted = _exercise(LoadType.WEIGHTED), _exercise(LoadType.ASSISTED)
    assert setVolume(weighted, None, 20, 70) is None
    assert setVolume(weighted, 10, None, 70) is None
    assert setVolume(weighted, 10, 20, None) == 200
    assert setVolume(_exercise(LoadType.WEIGHTED, perDumbbell=True), 10, 20, None) == 400
    assert setVolume(assisted, 10, -20, None) is None
    assert setVolume(assisted, 10, -20, 70) == 500


def test_one_rep_max():
    weighted = _exercise(LoadType.WEIGHTED)
    assert oneRepMax(weighted, 1, 100, None) == 100
    assert oneRepMax(weighted, 6, 100, None) == pytest.approx(120)
    assert oneRepMax(weighted, 12, 100, None) == pytest.approx(140)
    assert oneRepMax(_exercise(LoadType.WEIGHTED, perDumbbell=True), 6, 20, None) == pytest.approx(24)
    assert oneRepMax(_exercise(LoadType.ASSISTED), 6, -20, 70) == pytest.approx(60)


def test_no_one_rep_max():
    weighted = _exercise(LoadType.WEIGHTED)
    for amount in (None, 0, 13):
        assert oneRepMax(weighted, amount, 100, None) is None
    assert oneRepMax(weighted, 5, None, None) is None
    assert oneRepMax(_exercise(LoadType.ASSISTED), 5, -20, None) is None
    assert oneRepMax(_exercise(LoadType.BODYWEIGHT), 5, None, 70) is None
    assert oneRepMax(_exercise(LoadType.WEIGHTED, MeasureType.SECONDS), 5, 20, None) is None


def test_weight_problem():
    assert weightProblem(LoadType.BODYWEIGHT, None) is None
    assert weightProblem(LoadType.BODYWEIGHT, 5) is not None
    assert weightProblem(LoadType.WEIGHTED, None) is not None
    assert weightProblem(LoadType.WEIGHTED, -5) is not None
    assert weightProblem(LoadType.ASSISTED, 5) is not None
    assert weightProblem(LoadType.ASSISTED, -5) is None
