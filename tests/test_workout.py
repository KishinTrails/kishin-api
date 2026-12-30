"""
Tests for the progression rules in kishin_trails.workout.
"""

from __future__ import annotations

import pytest

from kishin_trails.workout import (
    Exercise,
    RoutineExercise,
    RoutineSet,
    Workout,
    WorkoutExercise,
    WorkoutSet,
    oneRepMax,
    resultTargets,
    setVolume,
    storeResults,
    weightProblem,
)
from kishin_trails.workout_types import LoadType, MeasureType, SideType

BODY_WEIGHT = 70.0


def _workout(load: LoadType, results: list, oneSided: bool = False, bodyWeight: float | None = BODY_WEIGHT) -> Workout:
    """A workout of one exercise; one-sided results alternate left and right. ``"skip"`` is a skipped set."""
    sides = (SideType.LEFT, SideType.RIGHT) if oneSided else (SideType.BOTH,)
    sets = []
    for index, result in enumerate(results):
        workoutSet = WorkoutSet(
            set_number=index // len(sides) + 1, side=sides[index % len(sides)], target_amount=10, target_weight_kg=20
        )
        if result == "skip":
            workoutSet.setSkipped(True)
        else:
            workoutSet.amount, workoutSet.weight_kg = result
        sets.append(workoutSet)
    exercise = Exercise(id=1, name="Example", measure=MeasureType.REPS, load=load, one_sided=oneSided)
    return Workout(
        body_weight_kg=bodyWeight, exercises=[WorkoutExercise(exercise_id=1, exercise=exercise, sets=sets)]
    )


def _routineExercise(exerciseId: int, *targets) -> RoutineExercise:
    return RoutineExercise(
        exercise_id=exerciseId,
        sets=[
            RoutineSet(set_number=number, target_amount=amount, target_weight_kg=weight)
            for number, (amount, weight) in enumerate(targets, start=1)
        ],
    )


def _targets(item: RoutineExercise) -> list:
    return [(target.target_amount, target.target_weight_kg) for target in item.sets]


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        ([(11, 20), (8, 25)], [(11, 20), (8, 25)]),
        ([(8, 20), (10, 20)], [(8, 20), (10, 20)]),
        (["skip", (9, 20), (None, None), (8, 20)], [(9, 20), (8, 20)]),
        ([(12, None), (None, 20), (0, 50)], []),
    ],
)
def test_results_of_the_sets_done(results, expected):
    assert resultTargets(_workout(LoadType.WEIGHTED, results).exercises[0]) == expected


@pytest.mark.parametrize(
    ("load", "bodyWeight", "left", "right", "expected"),
    [
        (LoadType.WEIGHTED, 70, (12, 20), (11, 20), [(11, 20)]),
        (LoadType.WEIGHTED, 70, (7, 22.5), (12, 20), [(7, 22.5)]),
        (LoadType.WEIGHTED, 70, (12, 20), "skip", [(12, 20)]),
        # Body weight 70: 8 x 50 = 400 against 7 x 60 = 420.
        (LoadType.ASSISTED, 70, (8, -20), (7, -10), [(8, -20)]),
        (LoadType.ASSISTED, None, (7, -10), (8, -20), [(8, -20)]),
        (LoadType.BODYWEIGHT, 70, (12, None), (9, None), [(9, None)]),
    ],
)
def test_the_weaker_side_counts(load, bodyWeight, left, right, expected):
    workout = _workout(load, [left, right], oneSided=True, bodyWeight=bodyWeight)
    assert resultTargets(workout.exercises[0]) == expected


@pytest.mark.parametrize(
    ("done", "expected"),
    [
        # As many sets as the routine, more, and fewer.
        ([(9, 20), (8, 20), (7, 20)], [(9, 20), (8, 20), (7, 20)]),
        ([(9, 20), (8, 20), (7, 20), (6, 20)], [(9, 20), (8, 20), (7, 20)]),
        ([(9, 20), (8, 20)], [(9, 20), (8, 20), (8, 20)]),
        ([(9, 20), "skip", (7, 20)], [(9, 20), (7, 20), (7, 20)]),
        (["skip", "skip", "skip"], [(10, 20), (10, 20), (10, 20)]),
    ],
)
def test_the_routine_keeps_its_number_of_sets(done, expected):
    item = _routineExercise(1, (10, 20), (10, 20), (10, 20))
    changed = storeResults(_workout(LoadType.WEIGHTED, done), [item])
    assert _targets(item) == expected
    assert changed == sum(target != (10, 20) for target in expected)


def test_every_routine_with_the_exercise_gets_the_results():
    items = [_routineExercise(1, (10, 20)), _routineExercise(1, (5, 30), (5, 30)), _routineExercise(2, (5, 30))]
    assert storeResults(_workout(LoadType.WEIGHTED, [(9, 22.5)]), items) == 3
    assert [_targets(item) for item in items] == [[(9, 22.5)], [(9, 22.5), (9, 22.5)], [(5, 30)]]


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
