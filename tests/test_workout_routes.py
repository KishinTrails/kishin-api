"""
Tests for the workout routes (kishin_trails.workout_routes) and the two halves
of a cross-training (kishin_trails.plan).

The plan of tests/plandata.py starts on this week's Monday, so the current week
is week 1. The made-up health database gives a body weight of 70 kg.
"""

from __future__ import annotations

import datetime

import pytest
from httpx import AsyncClient

from kishin_trails.plan_file import buildPlan
from kishin_trails.routine_file import parseRoutine, storeRoutine
from kishin_trails.training import ActivePlan, Plan, TrainingCompletion
from kishin_trails.workout import SkippedSet, Workout

from healthdata import NOW
from plandata import examplePlan
from routinedata import lowerRoutine, upperRoutine

pytestmark = pytest.mark.asyncio

LONG_RUN_DAY = (NOW - datetime.timedelta(days=1)).date()
#: Monday of the week of activity 1002, for the tests that link it.
RUN_WEEK = LONG_RUN_DAY - datetime.timedelta(days=LONG_RUN_DAY.weekday())
CROSS, LEGS, YOGA = 3, 4, 5


@pytest.fixture
def routines(db_session) -> tuple[int, int]:
    """Ids of the upper-body and lower-body routines."""
    upper = storeRoutine(db_session, parseRoutine(upperRoutine())).id
    lower = storeRoutine(db_session, parseRoutine(lowerRoutine())).id
    db_session.commit()
    return upper, lower


@pytest.fixture
def plan(db_session) -> Plan:
    today = datetime.datetime.now(datetime.UTC).date()
    row = buildPlan(examplePlan())
    db_session.add(row)
    db_session.flush()
    db_session.add(ActivePlan(plan_id=row.id, start_date=today - datetime.timedelta(days=today.weekday())))
    db_session.commit()
    return row


def _training(plan: Plan, position: int, week: int = 1) -> int:
    return next(t.id for t in plan.trainings if t.week_number == week and t.position == position)


async def _start(client: AsyncClient, routineId: int, **body) -> dict:
    response = await client.post("/api/workout", json={"routine_id": routineId, **body})
    assert response.status_code == 201, response.json()
    return response.json()


async def _enter(client: AsyncClient, workoutSet: dict, **numbers) -> None:
    response = await client.patch(f"/api/workout/sets/{workoutSet['id']}", json=numbers)
    assert response.status_code == 200, response.json()


async def _finish(client: AsyncClient, workoutId: int, **body) -> dict:
    response = await client.post(f"/api/workout/{workoutId}/finish", json=body)
    assert response.status_code == 200, response.json()
    return response.json()


async def _doLegs(client: AsyncClient, routineId: int, amount: int, weight: float, **body) -> dict:
    workout = await _start(client, routineId)
    await _enter(client, workout["exercises"][0]["sets"][0], amount=amount, weight_kg=weight)
    return await _finish(client, workout["id"], **body)


async def _planTraining(client: AsyncClient, position: int) -> dict:
    return (await client.get("/api/plan")).json()["weeks"][0]["trainings"][position - 1]


async def test_login_required(client: AsyncClient):
    for path in ("", "/routines", "/exercises", "/totals", "/1"):
        assert (await client.get(f"/api/workout{path}")).status_code == 401


async def test_routines_and_target_edit(authenticated_client: AsyncClient, routines):
    listed = (await authenticated_client.get("/api/workout/routines")).json()
    assert [(item["name"], item["training_type"]) for item in listed] == [
        ("Example Upper Body", "CROSS_TRAINING"), ("Example Lower Body", "LEG_DAY")
    ]
    squat = listed[1]["exercises"][0]["sets"][0]
    path = f"/api/workout/routines/sets/{squat['id']}"
    edited = await authenticated_client.patch(path, json={"target_amount": 8, "target_weight_kg": 35})
    assert (edited.json()["target_amount"], edited.json()["target_weight_kg"]) == (8, 35)
    assert (await authenticated_client.patch(path, json={"target_amount": 8})).status_code == 422
    assert (await authenticated_client.patch(path, json={"target_amount": 0, "target_weight_kg": 1})).status_code == 422
    missing = await authenticated_client.patch("/api/workout/routines/sets/999", json={"target_amount": 8})
    assert missing.status_code == 404


async def test_start_copies_targets_and_body_weight(authenticated_client: AsyncClient, health_engine, routines):
    workout = await _start(authenticated_client, routines[0])
    assert workout["body_weight_kg"] == 70.0
    assert (workout["sets_done"], workout["set_count"]) == (0, 6)
    assert [len(item["sets"]) for item in workout["exercises"]] == [2, 2, 1, 1]
    row = workout["exercises"][1]
    assert [item["side"] for item in row["sets"]] == ["LEFT", "RIGHT"]
    assert {item["target_weight_kg"] for item in row["sets"]} == {15}
    assert row["rest_sec"] == 60
    assert workout["training_id"] is None
    assert workout["asks_rpe"] is False


async def test_one_open_workout(authenticated_client: AsyncClient, routines):
    await _start(authenticated_client, routines[0])
    second = await authenticated_client.post("/api/workout", json={"routine_id": routines[1]})
    assert second.status_code == 409
    unknown = await authenticated_client.post("/api/workout", json={"routine_id": 999})
    assert unknown.status_code == 404


async def test_numbers_are_saved_one_by_one(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[0])
    press = workout["exercises"][0]["sets"][0]
    await _enter(authenticated_client, press, amount=9)
    await _enter(authenticated_client, press, weight_kg=22.5)
    await _enter(authenticated_client, press, weight_kg=22.5)
    read = (await authenticated_client.get(f"/api/workout/{workout['id']}")).json()
    stored = read["exercises"][0]["sets"][0]
    assert (stored["amount"], stored["weight_kg"]) == (9, 22.5)
    assert read["sets_done"] == 1
    await _enter(authenticated_client, press, amount=None)
    read = (await authenticated_client.get(f"/api/workout/{workout['id']}")).json()
    assert read["exercises"][0]["sets"][0]["amount"] is None
    assert read["exercises"][0]["sets"][0]["weight_kg"] == 22.5


async def test_numbers_refused(authenticated_client: AsyncClient, routines):
    exercises = (await _start(authenticated_client, routines[0]))["exercises"]
    for exercise, numbers in (
        (0, {"weight_kg": -5}), (2, {"weight_kg": 5}), (3, {"weight_kg": 5}), (0, {"amount": -1})
    ):
        path = f"/api/workout/sets/{exercises[exercise]['sets'][0]['id']}"
        assert (await authenticated_client.patch(path, json=numbers)).status_code == 422
    assert (await authenticated_client.patch("/api/workout/sets/999", json={"amount": 1})).status_code == 404


async def test_notes_and_last_results(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[1])
    squat = workout["exercises"][0]
    assert squat["last_sets"] == []
    note = await authenticated_client.patch(f"/api/workout/notes/{squat['id']}", json={"note": " Example note "})
    assert note.status_code == 204
    await _enter(authenticated_client, squat["sets"][0], amount=10, weight_kg=42.5)
    finished = await _finish(authenticated_client, workout["id"])
    assert finished["targets_changed"] == 1

    squat = (await _start(authenticated_client, routines[1]))["exercises"][0]
    assert squat["last_note"] == "Example note"
    assert squat["note"] is None
    assert (squat["last_sets"][0]["amount"], squat["last_sets"][0]["weight_kg"]) == (10, 42.5)
    assert squat["sets"][0]["target_weight_kg"] == 42.5
    too_long = await authenticated_client.patch(f"/api/workout/notes/{squat['id']}", json={"note": "x" * 201})
    assert too_long.status_code == 422


async def test_editing_a_routine_leaves_workouts(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[1])
    target = (await authenticated_client.get("/api/workout/routines")).json()[1]["exercises"][0]["sets"][0]
    await authenticated_client.patch(
        f"/api/workout/routines/sets/{target['id']}", json={"target_amount": 5, "target_weight_kg": 60}
    )
    read = (await authenticated_client.get(f"/api/workout/{workout['id']}")).json()
    assert read["exercises"][0]["sets"][0]["target_weight_kg"] == 40


async def test_finished_workout_is_closed(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[1])
    empty = await authenticated_client.post(f"/api/workout/{workout['id']}/finish", json={})
    assert empty.status_code == 422
    squat = workout["exercises"][0]
    await _enter(authenticated_client, squat["sets"][0], amount=10, weight_kg=40)
    await _finish(authenticated_client, workout["id"])
    assert (await authenticated_client.post(f"/api/workout/{workout['id']}/finish", json={})).status_code == 409
    late = await authenticated_client.patch(f"/api/workout/sets/{squat['sets'][0]['id']}", json={"amount": 5})
    assert late.status_code == 409
    note = await authenticated_client.patch(f"/api/workout/notes/{squat['id']}", json={"note": "late"})
    assert note.status_code == 409


async def test_list_delete_and_history(authenticated_client: AsyncClient, health_engine, routines):
    first = await _doLegs(authenticated_client, routines[1], 10, 40)
    second = await _doLegs(authenticated_client, routines[1], 9, 45)
    listed = (await authenticated_client.get("/api/workout")).json()
    assert [item["id"] for item in listed] == [second["workout"]["id"], first["workout"]["id"]]

    exercises = (await authenticated_client.get("/api/workout/exercises")).json()
    assert [item["name"] for item in exercises] == ["Example Squat"]
    path = f"/api/workout/exercises/{exercises[0]['id']}/history"
    sessions = (await authenticated_client.get(path)).json()["sessions"]
    assert [(item["volume"], item["best_weight_kg"]) for item in sessions] == [(400, 40), (405, 45)]

    assert (await authenticated_client.delete(f"/api/workout/{first['workout']['id']}")).status_code == 204
    assert (await authenticated_client.get(f"/api/workout/{first['workout']['id']}")).status_code == 404
    assert len((await authenticated_client.get(path)).json()["sessions"]) == 1
    assert (await authenticated_client.get("/api/workout/exercises/999/history")).status_code == 404


async def test_skip_a_set_and_undo(authenticated_client: AsyncClient, db_session, routines):
    workout = await _start(authenticated_client, routines[0])
    first, second = workout["exercises"][0]["sets"]
    path = f"/api/workout/{workout['id']}"
    await _enter(authenticated_client, first, amount=10, weight_kg=20)
    await _enter(authenticated_client, second, weight_kg=25)
    for _ in range(2):
        await _enter(authenticated_client, second, skipped=True)
    read = (await authenticated_client.get(path)).json()
    assert (read["sets_done"], read["set_count"], read["sets_skipped"]) == (1, 5, 1)
    stored = read["exercises"][0]["sets"][1]
    assert (stored["skipped"], stored["amount"], stored["weight_kg"]) == (True, None, None)

    await _enter(authenticated_client, second, skipped=False)
    assert (await authenticated_client.get(path)).json()["sets_skipped"] == 0
    await _enter(authenticated_client, second, skipped=True)
    await _enter(authenticated_client, second, amount=8)
    assert (await authenticated_client.get(path)).json()["exercises"][0]["sets"][1]["skipped"] is False

    response = await authenticated_client.patch(f"/api/workout/sets/{second['id']}", json={"skipped": True, "amount": 8})
    assert response.status_code == 422
    await _enter(authenticated_client, second, skipped=True)
    assert (await authenticated_client.delete(path)).status_code == 204
    assert db_session.query(SkippedSet).count() == 0


async def test_skipped_sets_are_left_out_of_the_next_targets(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[0])
    press, row = [item["sets"] for item in workout["exercises"][:2]]
    await _enter(authenticated_client, press[0], amount=11, weight_kg=20)
    await _enter(authenticated_client, press[1], skipped=True)
    await _enter(authenticated_client, row[0], amount=12, weight_kg=15)  # the left side only
    await _enter(authenticated_client, row[1], skipped=True)
    finished = await _finish(authenticated_client, workout["id"])
    assert finished["targets_changed"] == 3
    exercises = (await authenticated_client.get("/api/workout/routines")).json()[0]["exercises"]
    assert [item["target_amount"] for item in exercises[0]["sets"]] == [11, 11]
    assert exercises[1]["sets"][0]["target_amount"] == 12


async def test_add_a_set_to_this_workout_only(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[0])
    press, row = workout["exercises"][:2]

    async def add(item: dict) -> list[dict]:
        response = await authenticated_client.post("/api/workout/sets", json={"workout_exercise_id": item["id"]})
        assert response.status_code == 201, response.json()
        return response.json()

    added = await add(press)
    assert [(item["set_number"], item["side"], item["target_amount"], item["target_weight_kg"]) for item in added] == [
        (3, "BOTH", 8, 22.5)
    ]
    assert [(item["set_number"], item["side"]) for item in await add(row)] == [(2, "LEFT"), (2, "RIGHT")]
    await _enter(authenticated_client, added[0], amount=20, weight_kg=30)
    finished = await _finish(authenticated_client, workout["id"])
    assert finished["targets_changed"] == 2
    assert finished["workout"]["total_weight_kg"] == 1200
    assert finished["workout"]["set_count"] == 9
    exercises = (await authenticated_client.get("/api/workout/routines")).json()[0]["exercises"]
    assert [len(item["sets"]) for item in exercises[:2]] == [2, 1]

    again = await _start(authenticated_client, routines[0])
    assert len(again["exercises"][0]["sets"]) == 2
    assert [item["target_amount"] for item in again["exercises"][0]["sets"]] == [20, 20]
    assert len(again["exercises"][0]["last_sets"]) == 3


async def test_add_a_set_refused(authenticated_client: AsyncClient, routines):
    workout = await _start(authenticated_client, routines[1])
    body = {"workout_exercise_id": workout["exercises"][0]["id"]}
    for _ in range(19):
        assert (await authenticated_client.post("/api/workout/sets", json=body)).status_code == 201
    assert (await authenticated_client.post("/api/workout/sets", json=body)).status_code == 422
    assert (await authenticated_client.post("/api/workout/sets", json={"workout_exercise_id": 999})).status_code == 404
    await _enter(authenticated_client, workout["exercises"][0]["sets"][0], amount=10, weight_kg=40)
    await _finish(authenticated_client, workout["id"])
    assert (await authenticated_client.post("/api/workout/sets", json=body)).status_code == 409


async def test_total_weight_and_one_rep_max(authenticated_client: AsyncClient, health_engine, routines):
    workout = await _start(authenticated_client, routines[0])
    assert workout["total_weight_kg"] == 0
    press, row, pullUp, plank = [item["sets"] for item in workout["exercises"]]
    await _enter(authenticated_client, press[0], amount=10, weight_kg=20)  # a pair of dumbbells: 400
    await _enter(authenticated_client, press[1], amount=8)  # no weight entered: 0
    await _enter(authenticated_client, row[0], amount=10, weight_kg=15)  # 150
    await _enter(authenticated_client, row[1], amount=8, weight_kg=15)  # 120
    await _enter(authenticated_client, pullUp[0], amount=6, weight_kg=-20)  # 6 × (70 − 20) = 300
    await _enter(authenticated_client, plank[0], amount=60)  # timed: 0
    assert (await authenticated_client.get("/api/workout/totals")).json() == []
    await _finish(authenticated_client, workout["id"])
    await _doLegs(authenticated_client, routines[1], 10, 40)

    totals = (await authenticated_client.get("/api/workout/totals")).json()
    assert [item["total_weight_kg"] for item in totals] == [970, 400]
    assert totals[0]["workout_id"] == workout["id"]
    listed = (await authenticated_client.get("/api/workout")).json()
    assert [item["total_weight_kg"] for item in listed] == [400, 970]

    ids = {item["name"]: item["id"] for item in (await authenticated_client.get("/api/workout/exercises")).json()}
    found = {}
    for name, exerciseId in ids.items():
        history = (await authenticated_client.get(f"/api/workout/exercises/{exerciseId}/history")).json()
        found[name] = (history["sessions"][0]["volume"], history["sessions"][0]["one_rep_max_kg"])
    assert found["Example Press"] == (400, pytest.approx(20 * (1 + 10 / 30)))
    assert found["Example Pull-up"] == (300, pytest.approx(60))
    assert found["Example Plank"] == (60, None)


async def test_leg_day_workout_completes_the_week(authenticated_client: AsyncClient, routines, plan):
    workout = await _start(authenticated_client, routines[1])
    assert workout["training_id"] == _training(plan, LEGS)
    assert workout["asks_rpe"] is True
    card = await _planTraining(authenticated_client, LEGS)
    assert card["workout"] == {"id": workout["id"], "routine_name": "Example Lower Body", "finished": False}
    assert card["halves"] == []
    await _enter(authenticated_client, workout["exercises"][0]["sets"][0], amount=10, weight_kg=40)
    await _finish(authenticated_client, workout["id"], rpe=7)
    card = await _planTraining(authenticated_client, LEGS)
    assert card["completion"]["rpe"] == 7
    assert card["workout"]["finished"] is True

    await authenticated_client.delete(f"/api/plan/trainings/{_training(plan, LEGS)}/complete")
    assert len((await authenticated_client.get("/api/workout")).json()) == 1


async def test_workout_for_a_training_already_ticked(authenticated_client: AsyncClient, routines, plan):
    path = f"/api/plan/trainings/{_training(plan, LEGS)}/complete"
    assert (await authenticated_client.post(path, json={"rpe": 4})).status_code == 201
    finished = await _doLegs(authenticated_client, routines[1], 10, 40, rpe=9)
    assert finished["workout"]["training_id"] == _training(plan, LEGS)
    assert (await _planTraining(authenticated_client, LEGS))["completion"]["rpe"] == 4


async def test_start_for_a_given_training(authenticated_client: AsyncClient, routines, plan):
    wrong = await authenticated_client.post(
        "/api/workout", json={"routine_id": routines[1], "training_id": _training(plan, CROSS)}
    )
    assert wrong.status_code == 422
    unknown = await authenticated_client.post("/api/workout", json={"routine_id": routines[1], "training_id": 999})
    assert unknown.status_code == 404
    workout = await _start(authenticated_client, routines[1], training_id=_training(plan, LEGS, week=2))
    assert workout["training_id"] == _training(plan, LEGS, week=2)


async def test_deleted_plan_keeps_the_workout(authenticated_client: AsyncClient, db_session, routines, plan):
    finished = await _doLegs(authenticated_client, routines[1], 10, 40)
    db_session.query(ActivePlan).delete()
    db_session.delete(plan)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Workout, finished["workout"]["id"]).training_id is None


async def test_cross_training_run_then_workout(authenticated_client: AsyncClient, routines, plan):
    training = _training(plan, CROSS)
    run = await authenticated_client.post(f"/api/plan/trainings/{training}/halves/RUN", json={})
    assert run.status_code == 201
    assert run.json()["completion"] is None
    assert [item["completed_at"] is not None for item in run.json()["halves"]] == [True, False]

    workout = await _start(authenticated_client, routines[0])
    assert workout["asks_rpe"] is True
    await _enter(authenticated_client, workout["exercises"][3]["sets"][0], amount=50)
    await _finish(authenticated_client, workout["id"], rpe=6)
    card = await _planTraining(authenticated_client, CROSS)
    assert card["completion"]["rpe"] == 6
    assert all(item["completed_at"] for item in card["halves"])


async def test_cross_training_workout_then_run(authenticated_client: AsyncClient, routines, plan):
    workout = await _start(authenticated_client, routines[0])
    assert workout["asks_rpe"] is False
    await _enter(authenticated_client, workout["exercises"][3]["sets"][0], amount=50)
    await _finish(authenticated_client, workout["id"])
    card = await _planTraining(authenticated_client, CROSS)
    assert card["completion"] is None
    path = f"/api/plan/trainings/{_training(plan, CROSS)}/halves"
    assert (await authenticated_client.post(f"{path}/UPPER_BODY", json={})).status_code == 409
    done = await authenticated_client.post(f"{path}/RUN", json={"rpe": 5})
    assert done.json()["completion"]["rpe"] == 5

    assert (await authenticated_client.delete(f"{path}/RUN")).status_code == 204
    card = await _planTraining(authenticated_client, CROSS)
    assert card["completion"] is None
    assert [item["completed_at"] is not None for item in card["halves"]] == [False, True]
    assert (await authenticated_client.delete(f"{path}/RUN")).status_code == 404


async def test_cross_training_run_links_an_activity(
    authenticated_client: AsyncClient, db_session, health_engine, plan
):
    db_session.query(ActivePlan).one().start_date = RUN_WEEK
    db_session.commit()
    training = _training(plan, CROSS)
    candidates = await authenticated_client.get(f"/api/plan/trainings/{training}/candidates")
    assert "1002" in [item["activity_id"] for item in candidates.json()]
    path = f"/api/plan/trainings/{training}/halves"
    done = await authenticated_client.post(f"{path}/RUN", json={"activity_id": "1002"})
    assert done.json()["halves"][0]["activity"]["activity_id"] == "1002"

    longRun = _training(plan, 1)
    candidates = await authenticated_client.get(f"/api/plan/trainings/{longRun}/candidates")
    assert "1002" not in [item["activity_id"] for item in candidates.json()]
    twice = await authenticated_client.post(
        f"/api/plan/trainings/{longRun}/complete", json={"activity_id": "1002", "rpe": 4}
    )
    assert twice.status_code == 409


async def test_halves_refused(authenticated_client: AsyncClient, health_engine, plan):
    path = f"/api/plan/trainings/{_training(plan, CROSS)}/halves"
    for url, body, code in (
        (f"/api/plan/trainings/{_training(plan, LEGS)}/halves/RUN", {}, 422),
        (f"{path}/RUN", {"rpe": 5}, 422),
        (f"{path}/RUN", {"activity_id": "42"}, 404),
        (f"{path}/UPPER_BODY", {"activity_id": "1002"}, 422),
        (f"{path}/OTHER", {}, 422),
    ):
        assert (await authenticated_client.post(url, json=body)).status_code == code, url


async def test_ticking_the_whole_cross_training(authenticated_client: AsyncClient, plan):
    training = _training(plan, CROSS)
    done = await authenticated_client.post(f"/api/plan/trainings/{training}/complete", json={})
    assert done.status_code == 201
    assert all(item["completed_at"] for item in done.json()["halves"])
    assert (await authenticated_client.delete(f"/api/plan/trainings/{training}/complete")).status_code == 204
    card = await _planTraining(authenticated_client, CROSS)
    assert not any(item["completed_at"] for item in card["halves"])


async def test_cross_training_ticked_before_halves_existed(authenticated_client: AsyncClient, db_session, plan):
    training = next(t for t in plan.trainings if t.position == CROSS and t.week_number == 1)
    training.completion = TrainingCompletion(completed_at=datetime.datetime(2026, 1, 6, 18, 0))
    db_session.commit()
    card = await _planTraining(authenticated_client, CROSS)
    assert card["completion"] is not None
    assert all(item["completed_at"] for item in card["halves"])

    undone = await authenticated_client.delete(f"/api/plan/trainings/{training.id}/halves/RUN")
    assert undone.status_code == 204
    card = await _planTraining(authenticated_client, CROSS)
    assert card["completion"] is None
    assert [item["completed_at"] is not None for item in card["halves"]] == [False, True]


async def test_yoga_takes_no_rpe(authenticated_client: AsyncClient, plan):
    response = await authenticated_client.post(
        f"/api/plan/trainings/{_training(plan, YOGA)}/complete", json={"rpe": 3}
    )
    assert response.status_code == 422
