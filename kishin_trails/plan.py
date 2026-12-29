"""
Training plan router: the active plan's progression and manual completion.

A run is completed by linking a Garmin activity and entering an RPE (wiki
"Athlete Integration" §6). Any running activity of the training's week is
accepted, whatever its distance or duration. Leg day and yoga are ticked. Cross-training
has two halves, a run and an upper-body workout, and is done when both are. The plan
itself is imported from a local file with ``kishin plan import``; no route
creates or edits plans. Willpower is not computed here.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from kishin_trails import health
from kishin_trails.athlete import getHealthConnection
from kishin_trails.database import getDb
from kishin_trails.dependencies import requireLogin
from kishin_trails.schemas import (
    ActivitySummaryOut,
    CompleteHalfIn,
    CompleteTrainingIn,
    CompletionActivityOut,
    CompletionOut,
    PlanOut,
    PlanSegmentOut,
    PlanTrainingOut,
    PlanWeekOut,
    TrainingHalfOut,
    TrainingWorkoutOut,
    WeekRunningOut,
)
from kishin_trails.training import ACTIVE_PLAN_ID, ActivePlan, Plan, Training, TrainingCompletion, TrainingHalf
from kishin_trails.training_types import STRENGTH_TYPES, TICK_TYPES, HalfType, TrainingType
from kishin_trails.workout import Workout

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/plan", tags=["plan"], dependencies=[Depends(requireLogin)])

#: GarminDB sport of the activities that can complete a run.
RUNNING_SPORT = "running"


def optionalHealthConnection() -> Iterator[Connection | None]:
    """FastAPI dependency: a health database connection, or None when it is not configured or not reachable."""
    try:
        engine = health.sharedHealthEngine()
        conn = engine.connect()
    except (ValueError, SQLAlchemyError) as error:
        logger.info("Health database unavailable: %s", error)
        yield None
        return
    try:
        yield conn
    finally:
        conn.close()


DbSession = Annotated[Session, Depends(getDb)]
OptionalHealth = Annotated[Connection | None, Depends(optionalHealthConnection)]


def weekRange(startDate: datetime.date, weekNumber: int) -> tuple[datetime.date, datetime.date]:
    """Monday and Sunday of a plan week."""
    monday = startDate + datetime.timedelta(weeks=weekNumber - 1)
    return monday, monday + datetime.timedelta(days=6)


def trainingTargets(training: Training) -> tuple[float | None, int | None]:
    """Distance (km) and duration (s) targets of a training, None when it has none of that kind."""
    return training.total_distance_km or None, training.total_duration_sec or None


def activePlan(session: Session) -> tuple[ActivePlan, Plan] | None:
    """The active plan, or None."""
    active = session.get(ActivePlan, ACTIVE_PLAN_ID)
    if active is None:
        return None
    return active, active.plan


def getTraining(session: Session, trainingId: int) -> Training:
    """A training of any plan.

    Raises:
        HTTPException: 404 when it does not exist.
    """
    training = session.get(Training, trainingId)
    if training is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Training not found.")
    return training


def utcNow() -> datetime.datetime:
    """Now, as the naive UTC the game tables store."""
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def linkedActivityIds(session: Session) -> set[str]:
    """The Garmin activities that already complete a run or the run half of a cross-training."""
    completions = select(TrainingCompletion.activity_id).where(TrainingCompletion.activity_id.is_not(None))
    halves = select(TrainingHalf.activity_id).where(TrainingHalf.activity_id.is_not(None))
    return {activityId for query in (completions, halves) for activityId in session.scalars(query) if activityId}


def checkActivity(session: Session, conn: Connection | None, activityId: str) -> None:
    """Checks that a Garmin activity exists and completes nothing yet.

    Raises:
        HTTPException: 503 without the health database, 404 for an unknown activity, 409 for a linked one.
    """
    if conn is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The health database is not available."
        )
    if health.getActivity(conn, activityId) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found.")
    if activityId in linkedActivityIds(session):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="The activity already completes another training."
        )


def halfDone(training: Training, half: HalfType) -> bool:
    """Whether a half is done; a completed cross-training has both, also when it was ticked before halves existed."""
    return training.completion is not None or any(row.half is half for row in training.halves)


def completeHalf(training: Training, half: HalfType, activityId: str | None = None, rpe: int | None = None) -> None:
    """Records a half that is not done, and the completion when it is the second one."""
    now = utcNow()
    training.halves.append(TrainingHalf(half=half, completed_at=now, activity_id=activityId))
    if {row.half for row in training.halves} == set(HalfType):
        training.completion = TrainingCompletion(completed_at=now, rpe=rpe)


def _activityOut(activityId: str | None, conn: Connection | None) -> CompletionActivityOut | None:
    if activityId is None:
        return None
    summary = health.getActivity(conn, activityId) if conn is not None else None
    return CompletionActivityOut(
        activity_id=activityId,
        name=summary.name if summary else None,
        start_time=summary.start_time if summary else None,
        distance_km=summary.distance_km if summary else None,
        moving_sec=summary.moving_sec if summary else None,
    )


def _completionOut(completion: TrainingCompletion, conn: Connection | None) -> CompletionOut:
    return CompletionOut(
        completed_at=completion.completed_at,
        rpe=completion.rpe,
        activity=_activityOut(completion.activity_id, conn),
    )


def _halvesOut(training: Training, conn: Connection | None) -> list[TrainingHalfOut]:
    """Both halves of a cross-training; an empty list for another type."""
    if training.training_type is not TrainingType.CROSS_TRAINING:
        return []
    rows = {row.half: row for row in training.halves}
    # Ticked before halves existed: the halves were done when the whole was.
    fallback = training.completion.completed_at if training.completion is not None else None
    return [
        TrainingHalfOut(
            half=half.value,
            completed_at=rows[half].completed_at if half in rows else fallback,
            activity=_activityOut(rows[half].activity_id, conn) if half in rows else None,
        ) for half in HalfType
    ]


def _latestWorkouts(session: Session, trainings: list[Training]) -> dict[int, Workout]:
    """The latest workout of each gym training that has one, by training id."""
    ids = [training.id for training in trainings if training.training_type in STRENGTH_TYPES]
    workouts = session.scalars(select(Workout).where(Workout.training_id.in_(ids)).order_by(Workout.id))
    return {workout.training_id: workout for workout in workouts if workout.training_id is not None}


def _singleTrainingOut(session: Session, training: Training, conn: Connection | None) -> PlanTrainingOut:
    return _trainingOut(training, conn, _latestWorkouts(session, [training]))


def _trainingOut(training: Training, conn: Connection | None, workouts: dict[int, Workout]) -> PlanTrainingOut:
    workout = workouts.get(training.id)
    distanceKm, durationSec = trainingTargets(training)
    return PlanTrainingOut(
        id=training.id,
        position=training.position,
        type=training.training_type.value,
        is_tick=training.training_type in TICK_TYPES,
        target_distance_km=distanceKm,
        target_duration_sec=durationSec,
        segments=[
            PlanSegmentOut(
                position=segment.position,
                type=segment.segment_type.value,
                duration_sec=segment.duration_sec,
                distance_km=segment.target_distance_km,
                rpe_min=segment.target_rpe_min,
                rpe_max=segment.target_rpe_max,
                pace_min_km=segment.target_pace_min_km,
            ) for segment in training.segments
        ],
        completion=_completionOut(training.completion, conn) if training.completion else None,
        halves=_halvesOut(training, conn),
        workout=TrainingWorkoutOut(
            id=workout.id, routine_name=workout.routine_name, finished=workout.finished_at is not None
        ) if workout else None,
    )


def _weeklyRunning(conn: Connection, startDate: datetime.date, weekCount: int) -> dict[int, WeekRunningOut]:
    """Running activities of the plan's weeks, by week number."""
    first, _ = weekRange(startDate, 1)
    _, last = weekRange(startDate, weekCount)
    runs = health.queryActivities(
        conn,
        datetime.datetime.combine(first, datetime.time.min),
        datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min),
        RUNNING_SPORT,
    )
    weeks = {
        number: WeekRunningOut(run_count=0, run_km=0.0, run_moving_sec=0, longest_run_km=None)
        for number in range(1, weekCount + 1)
    }
    for run in runs:
        if run.start_time is None:
            continue
        number = (run.start_time.date() - startDate).days // 7 + 1
        week = weeks.get(number)
        if week is None:
            continue
        km = run.distance_km or 0.0
        week.run_count += 1
        week.run_km += km
        week.run_moving_sec += run.moving_sec or 0
        week.longest_run_km = max(week.longest_run_km or 0.0, km)
    return weeks


def _weeksOut(
    plan: Plan,
    startDate: datetime.date,
    conn: Connection | None,
    running: dict[int, WeekRunningOut] | None,
    workouts: dict[int, Workout],
) -> list[PlanWeekOut]:
    trainingsByWeek: dict[int, list[Training]] = {}
    for training in plan.trainings:
        trainingsByWeek.setdefault(training.week_number, []).append(training)

    weeks = []
    for week in plan.weeks:
        start, end = weekRange(startDate, week.week_number)
        weeks.append(
            PlanWeekOut(
                week_number=week.week_number,
                phase=week.phase.value,
                start=start,
                end=end,
                trainings=[
                    _trainingOut(training, conn, workouts) for training in trainingsByWeek.get(week.week_number, [])
                ],
                running=running.get(week.week_number) if running is not None else None,
            )
        )
    return weeks


@router.get(
    "",
    summary="Active plan progression",
    description="The active plan with its weeks, trainings, completions and the running Garmin recorded each week.",
    response_model=PlanOut,
)
def getPlan(session: DbSession, conn: OptionalHealth) -> PlanOut:
    """Progression of the active plan."""
    found = activePlan(session)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active plan.")
    active, plan = found

    weekCount = len(plan.weeks)
    running: dict[int, WeekRunningOut] | None = None
    if conn is not None:
        try:
            running = _weeklyRunning(conn, active.start_date, weekCount)
        except SQLAlchemyError as error:
            logger.info("Health database query failed: %s", error)
            conn = None

    today = datetime.datetime.now(health.localZone()).date()
    return PlanOut(
        plan_id=plan.id,
        name=plan.name,
        goal_type=plan.goal_type,
        target_fat_ratio=plan.target_fat_ratio,
        target_muscle_mass_kg=plan.target_muscle_mass_kg,
        start_date=active.start_date,
        current_week=active.currentWeek(today),
        week_count=weekCount,
        health_available=conn is not None,
        weeks=_weeksOut(plan, active.start_date, conn, running, _latestWorkouts(session, plan.trainings)),
    )


@router.get(
    "/trainings/{training_id}/candidates",
    summary="Activities that can complete a run",
    description=(
        "Garmin running activities of the training's week that are not linked to another training, "
        "for a run or for the run half of a cross-training."
    ),
    response_model=list[ActivitySummaryOut],
)
def getCandidates(
    training_id: int,
    session: DbSession,
    conn: Annotated[Connection, Depends(getHealthConnection)],
) -> list[health.Activity]:
    """Unlinked running activities of the training's week, oldest first."""
    training = getTraining(session, training_id)
    if training.training_type in TICK_TYPES and training.training_type is not TrainingType.CROSS_TRAINING:
        return []
    active = session.get(ActivePlan, ACTIVE_PLAN_ID)
    startDate = active.start_date if active is not None and active.plan_id == training.plan_id else None
    if startDate is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The training is not in the active plan.")

    monday, sunday = weekRange(startDate, training.week_number)
    linked = linkedActivityIds(session)
    activities = health.queryActivities(
        conn,
        datetime.datetime.combine(monday, datetime.time.min),
        datetime.datetime.combine(sunday + datetime.timedelta(days=1), datetime.time.min),
        RUNNING_SPORT,
    )
    return [activity for activity in activities if activity.activity_id not in linked]


@router.post(
    "/trainings/{training_id}/complete",
    summary="Mark a training done",
    description=(
        "A run takes a Garmin activity and an RPE; any distance or duration is accepted. "
        "Cross-training, with both its halves, and leg day take an optional RPE. Yoga takes neither."
    ),
    response_model=PlanTrainingOut,
    status_code=status.HTTP_201_CREATED,
)
def completeTraining(
    training_id: int,
    body: CompleteTrainingIn,
    session: DbSession,
    conn: OptionalHealth,
) -> PlanTrainingOut:
    """Records the completion."""
    training = getTraining(session, training_id)
    if training.completion is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The training is already done.")

    if training.training_type in TICK_TYPES:
        if body.activity_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="A tick item takes no activity."
            )
        if body.rpe is not None and training.training_type not in STRENGTH_TYPES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Yoga takes no RPE.")
    else:
        if body.activity_id is None or body.rpe is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="A run needs an activity and an RPE."
            )
        checkActivity(session, conn, body.activity_id)

    if training.training_type is TrainingType.CROSS_TRAINING:
        for half in HalfType:
            if not halfDone(training, half):
                completeHalf(training, half, rpe=body.rpe)
    else:
        training.completion = TrainingCompletion(completed_at=utcNow(), activity_id=body.activity_id, rpe=body.rpe)
    session.commit()
    session.refresh(training)
    return _singleTrainingOut(session, training, conn)


@router.delete(
    "/trainings/{training_id}/complete",
    summary="Undo a completion",
    status_code=status.HTTP_204_NO_CONTENT,
)
def uncompleteTraining(training_id: int, session: DbSession) -> None:
    """Removes the completion, and both halves of a cross-training. Workouts stay."""
    training = getTraining(session, training_id)
    if training.completion is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The training is not done.")
    training.completion = None
    training.halves.clear()
    session.commit()


def _crossTraining(session: Session, trainingId: int) -> Training:
    """A cross-training, or 404 / 422."""
    training = getTraining(session, trainingId)
    if training.training_type is not TrainingType.CROSS_TRAINING:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Only a cross-training has halves."
        )
    return training


@router.post(
    "/trainings/{training_id}/halves/{half}",
    summary="Mark one half of a cross-training done",
    description=(
        "The run takes an optional Garmin activity. The second half completes the training and takes an "
        "optional RPE for the whole session."
    ),
    response_model=PlanTrainingOut,
    status_code=status.HTTP_201_CREATED,
)
def completeTrainingHalf(
    training_id: int,
    half: HalfType,
    body: CompleteHalfIn,
    session: DbSession,
    conn: OptionalHealth,
) -> PlanTrainingOut:
    """Records one half."""
    training = _crossTraining(session, training_id)
    if halfDone(training, half):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This half is already done.")
    if body.rpe is not None and not training.halves:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The RPE is given with the second half."
        )
    if body.activity_id is not None:
        if half is not HalfType.RUN:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Only the run takes an activity."
            )
        checkActivity(session, conn, body.activity_id)

    completeHalf(training, half, body.activity_id, body.rpe)
    session.commit()
    session.refresh(training)
    return _singleTrainingOut(session, training, conn)


@router.delete(
    "/trainings/{training_id}/halves/{half}",
    summary="Undo one half of a cross-training",
    status_code=status.HTTP_204_NO_CONTENT,
)
def uncompleteTrainingHalf(training_id: int, half: HalfType, session: DbSession) -> None:
    """Removes one half and the completion; the other half stays. Workouts stay."""
    training = _crossTraining(session, training_id)
    if not halfDone(training, half):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This half is not done.")
    if training.completion is not None:
        for other in HalfType:
            # Ticked before halves existed: keep the other half as a row of its own.
            if other is not half and not any(row.half is other for row in training.halves):
                training.halves.append(TrainingHalf(half=other, completed_at=training.completion.completed_at))
        training.completion = None
    training.halves = [row for row in training.halves if row.half is not half]
    session.commit()
