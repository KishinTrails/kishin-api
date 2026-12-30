"""
Tests for the groups of exercises: their file, `kishin exercises …`, and
replacing an exercise during a workout (the /workout/replacements routes).
"""

from __future__ import annotations

import json

import pytest
from httpx import AsyncClient
from typer.testing import CliRunner

from kishin_trails.cli import app
from kishin_trails.exercise_groups import ExerciseGroup
from kishin_trails.group_file import parseGroups, storeGroups
from kishin_trails.routine_file import RoutineFileError, parseRoutine, storeRoutine
from kishin_trails.workout import Exercise, ReplacedExercise, Routine

from routinedata import exerciseGroups, lowerRoutine, upperRoutine

runner = CliRunner()

PRESS, ROW, PULL_UP = 0, 1, 2


@pytest.fixture
def routine(db_session) -> int:
    """Id of the upper-body routine, stored with the groups."""
    routineId = storeRoutine(db_session, parseRoutine(upperRoutine())).id
    storeGroups(db_session, parseGroups(exerciseGroups()))
    db_session.commit()
    return routineId


@pytest.fixture
def importFile(tmp_path):
    """Writes groups to a file and imports it."""
    def run(data: dict):
        path = tmp_path / "exercises.json"
        path.write_text(json.dumps(data))
        return runner.invoke(app, ["exercises", "import", str(path)])

    return run


class Session:
    """The open workout, driven through the API."""

    def __init__(self, client: AsyncClient):
        self.client = client
        self.workout: dict = {}

    async def start(self, routineId: int) -> None:
        response = await self.client.post("/api/workout", json={"routine_id": routineId})
        assert response.status_code == 201, response.json()
        self.workout = response.json()

    def item(self, place: int) -> dict:
        return self.workout["exercises"][place]

    def targets(self, place: int) -> list:
        return [(item["target_amount"], item["target_weight_kg"]) for item in self.item(place)["sets"]]

    async def offered(self, place: int) -> dict:
        response = await self.client.get(f"/api/workout/replacements/{self.item(place)['id']}")
        assert response.status_code == 200, response.json()
        return {item["exercise"]["name"]: item for item in response.json()["alternatives"]}

    async def replace(self, place: int, name: str) -> None:
        exerciseId = (await self.offered(place))[name]["exercise"]["id"]
        response = await self.client.post(
            f"/api/workout/replacements/{self.item(place)['id']}", json={"exercise_id": exerciseId}
        )
        assert response.status_code == 200, response.json()
        self.workout = response.json()
        assert self.item(place)["exercise"]["name"] == name

    async def enter(self, place: int, *results) -> None:
        for workoutSet, (amount, weight) in zip(self.item(place)["sets"], results):
            response = await self.client.patch(
                f"/api/workout/sets/{workoutSet['id']}", json={"amount": amount, "weight_kg": weight}
            )
            assert response.status_code == 200, response.json()

    async def finish(self) -> dict:
        response = await self.client.post(f"/api/workout/{self.workout['id']}/finish", json={})
        assert response.status_code == 200, response.json()
        return response.json()


@pytest.fixture
def session(authenticated_client: AsyncClient) -> Session:
    return Session(authenticated_client)


def _targets(alternative: dict) -> list:
    return [(item["target_amount"], item["target_weight_kg"]) for item in alternative["sets"]]


@pytest.mark.asyncio
async def test_first_time_uses_the_sets_of_the_file(session, routine):
    await session.start(routine)
    # Row and pull-up are in the same group, and both are in the workout. Plank has no group.
    assert [item["can_replace"] for item in session.workout["exercises"]] == [True, True, True, False]
    assert set(await session.offered(ROW)) == {"Example Cable Row", "Example Chin-up"}
    offered = (await session.offered(PRESS))["Example Machine Press"]
    assert (_targets(offered), offered["last_date"], offered["original"]) == ([(12, 40), (12, 40)], None, False)

    await session.replace(PRESS, "Example Machine Press")
    press = session.item(PRESS)
    assert (press["replaces"], press["rest_sec"], press["position"]) == ("Example Press", 75, 1)
    assert session.targets(PRESS) == [(12, 40), (12, 40)]


@pytest.mark.asyncio
async def test_muscles_are_listed(session, routine):
    await session.start(routine)
    response = await session.client.get(f"/api/workout/replacements/{session.item(PRESS)['id']}")
    assert response.json()["muscles"] == ["chest", "triceps"]


@pytest.mark.asyncio
async def test_results_go_to_the_exercise_done(session, routine):
    await session.start(routine)
    await session.replace(PRESS, "Example Machine Press")
    await session.enter(PRESS, (10, 45), (8, 45))
    finished = await session.finish()
    assert finished["targets_changed"] == 0
    assert finished["workout"]["exercises"][PRESS]["replaces"] == "Example Press"
    assert finished["workout"]["exercises"][PRESS]["can_replace"] is False
    names = [item["name"] for item in (await session.client.get("/api/workout/exercises")).json()]
    assert names == ["Example Machine Press"]

    # The next workout starts with the routine's exercise and its targets again.
    await session.start(routine)
    assert session.item(PRESS)["exercise"]["name"] == "Example Press"
    assert session.item(PRESS)["replaces"] is None
    assert session.targets(PRESS) == [(10, 20), (8, 22.5)]
    offered = (await session.offered(PRESS))["Example Machine Press"]
    assert _targets(offered) == [(10, 45), (8, 45)]
    assert offered["last_date"] is not None


@pytest.mark.asyncio
async def test_the_last_time_counts_even_when_weaker(session, routine):
    for result in ((12, 50), (6, 45)):
        await session.start(routine)
        await session.replace(PRESS, "Example Machine Press")
        await session.enter(PRESS, result)
        await session.finish()
    await session.start(routine)
    await session.replace(PRESS, "Example Machine Press")
    assert session.targets(PRESS) == [(6, 45), (6, 45)]
    # A workout with a repetition count and no weight has no result to take.
    await session.enter(PRESS, (20, None))
    await session.enter(ROW, (10, 15))
    await session.finish()
    await session.start(routine)
    assert _targets((await session.offered(PRESS))["Example Machine Press"]) == [(6, 45), (6, 45)]


@pytest.mark.asyncio
async def test_a_replacement_updates_the_routines_that_have_it(session, routine, db_session):
    other = lowerRoutine()
    other["exercises"].append(
        {"name": "Example Machine Press", "load": "WEIGHTED", "rest_sec": 60, "sets": [{"reps": 5, "weight_kg": 60}] * 3}
    )
    otherId = storeRoutine(db_session, parseRoutine(other)).id
    db_session.commit()
    await session.start(routine)
    await session.replace(PRESS, "Example Machine Press")
    await session.enter(PRESS, (10, 45), (8, 45))
    assert (await session.finish())["targets_changed"] == 3
    await session.start(otherId)
    assert session.targets(1) == [(10, 45), (8, 45), (8, 45)]


@pytest.mark.asyncio
async def test_one_sided_and_assisted(session, routine):
    await session.start(routine)
    await session.replace(PULL_UP, "Example Cable Row")
    assert [item["side"] for item in session.item(PULL_UP)["sets"]] == ["LEFT", "RIGHT"]
    assert session.targets(PULL_UP) == [(12, 10), (12, 10)]
    await session.enter(PULL_UP, (12, 12.5), (10, 12.5))
    await session.replace(ROW, "Example Chin-up")
    assert [item["side"] for item in session.item(ROW)["sets"]] == ["BOTH"]
    await session.enter(ROW, (5, -30))
    await session.finish()

    await session.start(routine)
    offered = await session.offered(PULL_UP)
    assert _targets(offered["Example Cable Row"]) == [(10, 12.5)]
    assert _targets(offered["Example Chin-up"]) == [(5, -30)]


@pytest.mark.asyncio
async def test_replace_twice_and_go_back(session, routine, db_session):
    await session.start(routine)
    added = await session.client.post(
        "/api/workout/sets", json={"workout_exercise_id": session.item(PULL_UP)["id"]}
    )
    assert added.status_code == 201
    await session.client.patch(f"/api/workout/sets/{added.json()[0]['id']}", json={"skipped": True})
    await session.replace(PULL_UP, "Example Cable Row")
    await session.replace(PULL_UP, "Example Chin-up")
    assert session.item(PULL_UP)["replaces"] == "Example Pull-up"
    offered = await session.offered(PULL_UP)
    assert list(offered) == ["Example Pull-up", "Example Cable Row"]
    assert offered["Example Pull-up"]["original"] is True
    await session.replace(PULL_UP, "Example Pull-up")
    assert session.item(PULL_UP)["replaces"] is None
    assert session.item(PULL_UP)["rest_sec"] == 120
    assert session.targets(PULL_UP) == [(8, -20), (8, -20)]
    assert db_session.query(ReplacedExercise).count() == 0


@pytest.mark.asyncio
async def test_a_replaced_exercise_can_take_another_place(session, routine):
    await session.start(routine)
    await session.replace(PULL_UP, "Example Chin-up")
    offered = (await session.offered(ROW))["Example Pull-up"]
    # Listed by its name in the group: the rest time and the targets are those of the routine.
    assert (offered["rest_sec"], _targets(offered)) == (120, [(8, -20)])
    await session.replace(ROW, "Example Pull-up")
    assert "Example Pull-up" not in await session.offered(PULL_UP)
    assert "Example Row" in await session.offered(PULL_UP)


@pytest.mark.asyncio
async def test_refused_while_a_number_is_entered(session, routine):
    await session.start(routine)
    press = session.item(PRESS)
    machine = (await session.offered(PRESS))["Example Machine Press"]["exercise"]["id"]
    path = f"/api/workout/replacements/{press['id']}"
    for numbers in ((10, None), (None, 20)):
        await session.enter(PRESS, numbers)
        assert (await session.client.post(path, json={"exercise_id": machine})).status_code == 409
    await session.enter(PRESS, (None, None))
    assert (await session.client.post(path, json={"exercise_id": 999})).status_code == 422
    assert (await session.client.post(path, json={"exercise_id": press["exercise"]["id"]})).status_code == 422
    await session.replace(PRESS, "Example Machine Press")

    await session.enter(ROW, (10, 15))
    await session.finish()
    assert (await session.client.get(path)).status_code == 409
    assert (await session.client.post(path, json={"exercise_id": machine})).status_code == 409
    assert (await session.client.get("/api/workout/replacements/999")).status_code == 404


@pytest.mark.asyncio
async def test_deleting_a_workout_with_a_replacement(session, routine, db_session):
    await session.start(routine)
    await session.replace(PRESS, "Example Machine Press")
    assert (await session.client.delete(f"/api/workout/{session.workout['id']}")).status_code == 204
    assert db_session.query(ReplacedExercise).count() == 0


@pytest.mark.asyncio
async def test_import_during_a_workout(session, routine, importFile, db_session):
    await session.start(routine)
    await session.replace(PRESS, "Example Machine Press")
    assert importFile({"groups": exerciseGroups()["groups"][1:]}).exit_code == 0
    db_session.expire_all()
    # The group is gone; going back stays possible.
    assert list(await session.offered(PRESS)) == ["Example Press"]
    await session.replace(PRESS, "Example Press")
    assert session.item(PRESS)["can_replace"] is False


@pytest.mark.asyncio
async def test_login_required(client: AsyncClient):
    assert (await client.get("/api/workout/replacements/1")).status_code == 401


def test_import_list_export(routine, importFile, db_session):
    data = exerciseGroups()
    listed = runner.invoke(app, ["exercises", "list"]).output
    assert "Example Presses (chest, triceps)" in listed
    assert "  2. Example Machine Press" in listed
    assert json.loads(runner.invoke(app, ["exercises", "export"]).output) == data

    result = importFile({"groups": data["groups"][:1]})
    assert result.exit_code == 0, result.output
    assert "Example Pulls" in result.output
    db_session.expire_all()
    assert [group.name for group in db_session.query(ExerciseGroup)] == ["Example Presses"]
    # Exercises of the removed group stay only when the routine has them.
    names = {exercise.name for exercise in db_session.query(Exercise)}
    assert "Example Row" in names and "Example Cable Row" not in names


def test_replacing_the_routine_keeps_the_groups(routine, db_session):
    changed = upperRoutine()
    changed["exercises"] = changed["exercises"][3:]
    storeRoutine(db_session, parseRoutine(changed), replace=True)
    db_session.commit()
    assert len(db_session.query(Routine).one().exercises) == 1
    assert [len(group.exercises) for group in db_session.query(ExerciseGroup)] == [2, 4]


def test_a_refused_import_keeps_the_groups(routine, importFile, db_session):
    unknown = exerciseGroups()
    unknown["groups"][0]["exercises"][0] = "Example Unknown"
    result = importFile(unknown)
    assert result.exit_code == 1
    assert "Example Unknown" in result.output
    other = exerciseGroups()
    other["groups"][0]["exercises"][0] = {
        "name": "Example Press", "load": "WEIGHTED", "rest_sec": 60, "sets": [{"reps": 5, "weight_kg": 5}]
    }
    assert "another per_dumbbell" in importFile(other).output
    db_session.expire_all()
    assert db_session.query(ExerciseGroup).count() == 2


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda groups: groups[0].pop("muscles"), "muscles"),
        (lambda groups: groups[0].update(muscles=[]), "muscles"),
        (lambda groups: groups[0]["exercises"].pop(), "exercises"),
        (lambda groups: groups[1]["exercises"].append("Example Press"), "exercises listed twice: Example Press"),
        (lambda groups: groups[1].update(name="Example Presses"), "groups listed twice"),
        (lambda groups: groups[0]["exercises"][1].pop("rest_sec"), "rest_sec"),
    ],
)
def test_file_problems(change, message):
    data = exerciseGroups()
    change(data["groups"])
    with pytest.raises(RoutineFileError) as caught:
        parseGroups(data)
    assert message in str(caught.value)
