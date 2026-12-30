"""
Tests for the routine file format and `kishin routine …`.
"""

from __future__ import annotations

import datetime
import json

import pytest
from typer.testing import CliRunner

from kishin_trails.cli import app
from kishin_trails.routine_file import RoutineFileError, parseRoutine, storeRoutine
from kishin_trails.workout import Exercise, Routine, Workout, startWorkout

from routinedata import lowerRoutine, upperRoutine

runner = CliRunner()


def _run(*args: str):
    return runner.invoke(app, ["routine", *args])


@pytest.fixture
def importFile(tmp_path):
    """Writes a routine to a file and imports it."""
    def run(data: dict, *extra: str):
        path = tmp_path / "routine.json"
        path.write_text(json.dumps(data))
        return _run("import", str(path), *extra)

    return run


def test_import_list_show(db_session, importFile):
    result = importFile(upperRoutine())
    assert result.exit_code == 0, result.output
    assert "Example Upper Body  (4 exercises, completes CROSS_TRAINING)" in _run("list").output
    shown = _run("show", "1").output
    assert "1. Example Press (weighted, per dumbbell, rest 90 s): 10 x 20 kg, 8 x 22.5 kg" in shown
    assert "2. Example Row (weighted, each side, rest 60 s): 10 x 15 kg" in shown
    assert "3. Example Pull-up (assisted, rest 120 s): 8 x -20 kg" in shown
    assert "4. Example Plank (bodyweight, rest 45 s): 45 s" in shown


def test_export_gives_the_file_back_with_current_targets(db_session, importFile):
    importFile(upperRoutine())
    db_session.query(Routine).one().exercises[0].sets[0].target_weight_kg = 25
    db_session.commit()
    expected = upperRoutine()
    expected["exercises"][0]["sets"][0]["weight_kg"] = 25
    assert json.loads(_run("export", "1").output) == expected


def test_same_name_needs_replace(db_session, importFile):
    importFile(upperRoutine())
    changed = upperRoutine()
    changed["exercises"] = changed["exercises"][:1]
    refused = importFile(changed)
    assert refused.exit_code == 1
    assert "--replace" in refused.output
    assert importFile(changed, "--replace").exit_code == 0
    db_session.expire_all()
    assert len(db_session.query(Routine).one().exercises) == 1
    assert [exercise.name for exercise in db_session.query(Exercise)] == ["Example Press"]


def test_a_recorded_exercise_keeps_its_kind(db_session):
    routine = storeRoutine(db_session, parseRoutine(lowerRoutine()))
    db_session.add(startWorkout(routine, datetime.datetime(2026, 1, 5), None, None))
    db_session.commit()
    changed = lowerRoutine()
    changed["exercises"][0] |= {"load": "BODYWEIGHT", "sets": [{"reps": 10}]}
    with pytest.raises(RoutineFileError, match="exists with another load"):
        storeRoutine(db_session, parseRoutine(changed), replace=True)
    db_session.rollback()
    assert len(db_session.query(Routine).one().exercises) == 1


def test_delete_keeps_the_workouts(db_session, importFile):
    importFile(lowerRoutine())
    db_session.add(startWorkout(db_session.query(Routine).one(), datetime.datetime(2026, 1, 5), None, None))
    db_session.commit()
    assert _run("delete", "1", "--yes").exit_code == 0
    db_session.expire_all()
    workout = db_session.query(Workout).one()
    assert workout.routine_id is None
    assert workout.routine_name == "Example Lower Body"
    assert workout.exercises[0].exercise.name == "Example Squat"
    assert workout.exercises[0].sets[0].routine_set_id is None


def test_replace_leaves_the_workouts(db_session, importFile):
    importFile(lowerRoutine())
    workout = startWorkout(db_session.query(Routine).one(), datetime.datetime(2026, 1, 5), None, None)
    workout.exercises[0].sets[0].amount, workout.exercises[0].sets[0].weight_kg = 9, 45
    workout.finished_at = datetime.datetime(2026, 1, 5, 1)
    db_session.add(workout)
    db_session.commit()
    changed = lowerRoutine()
    changed["exercises"] = [
        {"name": "Example Lunge", "load": "WEIGHTED", "rest_sec": 60, "sets": [{"reps": 8, "weight_kg": 10}]}
    ]
    assert importFile(changed, "--replace").exit_code == 0
    db_session.expire_all()
    done = db_session.query(Workout).one().exercises[0]
    assert (done.exercise.name, done.rest_sec) == ("Example Squat", 120)
    stored = done.sets[0]
    assert (stored.target_amount, stored.target_weight_kg, stored.amount, stored.weight_kg) == (10, 40, 9, 45)


def test_unknown_routine(db_session):
    for command in (["show", "42"], ["export", "42"], ["delete", "42", "--yes"]):
        assert _run(*command).exit_code == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda e: e.pop("rest_sec"), "rest_sec"),
        (lambda e: e["sets"].append({"seconds": 30, "weight_kg": 20}), "every set"),
        (lambda e: e["sets"].append({"reps": 5, "seconds": 5, "weight_kg": 20}), "exactly one"),
        (lambda e: e["sets"].append({"reps": 5}), "A weight is needed"),
        (lambda e: e["sets"].append({"reps": 5, "weight_kg": -5}), "cannot be negative"),
        (lambda e: e.update(load="BODYWEIGHT"), "takes no weight"),
        (lambda e: e.update(sets=[]), "sets"),
        (lambda e: e.update(name="Example Row"), "listed twice"),
        (lambda e: e.update(colour="red"), "colour"),
    ],
)
def test_file_problems(change, message):
    data = upperRoutine()
    change(data["exercises"][0])
    with pytest.raises(RoutineFileError) as caught:
        parseRoutine(data)
    assert message in str(caught.value)


def test_completes_only_gym_trainings():
    with pytest.raises(RoutineFileError, match="completes must be"):
        parseRoutine(upperRoutine() | {"completes": "YOGA"})
