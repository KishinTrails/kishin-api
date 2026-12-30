"""
Workout router: routines, workouts and the history of an exercise.

Routines are imported from a local file with ``kishin routine import``; the
routes only edit their targets. A workout is started from a routine, its numbers
are saved one by one, sets can be skipped or added, and an exercise can be
replaced with another one of its group. Finishing it makes the results the next
targets and completes the plan training it is linked to: leg day, or the
upper-body half of a cross-training. At most one workout is open at a time.
"""

from __future__ import annotations

import datetime
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from kishin_trails import health
from kishin_trails.dependencies import requireLogin
from kishin_trails.exercise_groups import alternatives, hasNumbers, replaceExercise
from kishin_trails.plan import DbSession, OptionalHealth, activePlan, completeHalf, halfDone, utcNow
from kishin_trails.schemas import (
    AddSetIn,
    AlternativeOut,
    AlternativesOut,
    ExerciseHistoryOut,
    ExerciseOut,
    ExerciseSessionOut,
    FinishedWorkoutOut,
    FinishWorkoutIn,
    ReplaceExerciseIn,
    RoutineOut,
    RoutineSetOut,
    RoutineTargetIn,
    SaveNoteIn,
    SaveSetIn,
    SetResultOut,
    SetTargetOut,
    StartWorkoutIn,
    WorkoutExerciseOut,
    WorkoutOut,
    WorkoutSetOut,
    WorkoutSummaryOut,
    WorkoutTotalOut,
)
from kishin_trails.training import Training, TrainingCompletion
from kishin_trails.training_types import HalfType, TrainingType
from kishin_trails.workout import (
    Exercise,
    Routine,
    RoutineExercise,
    RoutineSet,
    Workout,
    WorkoutExercise,
    WorkoutSet,
    addSet,
    isDone,
    oneRepMax,
    setVolume,
    startWorkout,
    storeResults,
    totalWeight,
    weightProblem,
)

logger = logging.getLogger(__name__)

#: Most sets of one exercise in a workout to which another can be added.
MAX_SETS = 20

router = APIRouter(prefix="/workout", tags=["workout"], dependencies=[Depends(requireLogin)])


def _notFound(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found.")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _getWorkout(session: Session, workoutId: int) -> Workout:
    workout = session.get(Workout, workoutId)
    if workout is None:
        raise _notFound("Workout")
    return workout


def _getItem(session: Session, workoutExerciseId: int) -> WorkoutExercise:
    """An exercise of a workout that is still open."""
    item = session.get(WorkoutExercise, workoutExerciseId)
    if item is None:
        raise _notFound("Exercise")
    _checkOpen(item.workout)
    return item


def _checkOpen(workout: Workout) -> None:
    if workout.finished_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The workout is finished.")


def _bodyWeight(conn: Connection | None) -> float | None:
    """The latest Withings weight in kg, or None."""
    if conn is None:
        return None
    try:
        return health.latestMeasure(conn, health.WITHINGS_TYPES["weight"])
    except SQLAlchemyError as error:
        logger.info("Health database query failed: %s", error)
        return None


def _currentTraining(session: Session, trainingType: TrainingType) -> Training | None:
    """The training of that type in the active plan's current week, or None."""
    found = activePlan(session)
    if found is None:
        return None
    active, plan = found
    week = active.currentWeek(datetime.datetime.now(health.localZone()).date())
    return next(
        (item for item in plan.trainings if item.week_number == week and item.training_type is trainingType), None
    )


def _summary(workout: Workout) -> WorkoutSummaryOut:
    sets = [(item.exercise.load, workoutSet) for item in workout.exercises for workoutSet in item.sets]
    return WorkoutSummaryOut(
        id=workout.id,
        routine_name=workout.routine_name,
        training_id=workout.training_id,
        started_at=workout.started_at,
        finished_at=workout.finished_at,
        sets_done=sum(1 for load, workoutSet in sets if isDone(load, workoutSet)),
        set_count=sum(1 for _, workoutSet in sets if not workoutSet.skipped),
        sets_skipped=sum(1 for _, workoutSet in sets if workoutSet.skipped),
        total_weight_kg=totalWeight(workout),
    )


def _lastTime(session: Session, workout: Workout, exerciseId: int) -> WorkoutExercise | None:
    """The exercise in the last finished workout, before this one, that has a result for it."""
    return session.scalars(
        select(WorkoutExercise)
        .join(WorkoutExercise.workout)
        .where(
            WorkoutExercise.exercise_id == exerciseId,
            Workout.id < workout.id,
            Workout.finished_at.is_not(None),
            WorkoutExercise.sets.any(WorkoutSet.amount.is_not(None)),
        )
        .order_by(Workout.id.desc())
        .limit(1)
    ).first()


def _asksRpe(session: Session, workout: Workout) -> bool:
    """Whether finishing the workout completes its plan training."""
    training = session.get(Training, workout.training_id) if workout.training_id is not None else None
    if workout.finished_at is not None or training is None or training.completion is not None:
        return False
    return training.training_type is TrainingType.LEG_DAY or halfDone(training, HalfType.RUN)


def _workoutOut(session: Session, workout: Workout) -> WorkoutOut:
    exercises = []
    for item in workout.exercises:
        last = _lastTime(session, workout, item.exercise_id)
        exercises.append(
            WorkoutExerciseOut(
                id=item.id,
                position=item.position,
                exercise=ExerciseOut.model_validate(item.exercise),
                rest_sec=item.rest_sec,
                note=item.note,
                replaces=item.replaced.exercise.name if item.replaced else None,
                can_replace=workout.finished_at is None and bool(alternatives(session, item)[1]),
                sets=[WorkoutSetOut.model_validate(workoutSet) for workoutSet in item.sets],
                last_date=last.workout.started_at if last else None,
                last_note=last.note if last else None,
                last_sets=[SetResultOut.model_validate(workoutSet) for workoutSet in last.sets] if last else [],
            )
        )
    return WorkoutOut(
        **_summary(workout).model_dump(),
        body_weight_kg=workout.body_weight_kg,
        asks_rpe=_asksRpe(session, workout),
        exercises=exercises,
    )


@router.get("/routines", summary="Routines with their current targets", response_model=list[RoutineOut])
def getRoutines(session: DbSession) -> list[Routine]:
    """Every routine, by id."""
    return list(session.scalars(select(Routine).order_by(Routine.id)))


@router.patch("/routines/sets/{set_id}", summary="Edit the target of one set", response_model=RoutineSetOut)
def editTarget(set_id: int, body: RoutineTargetIn, session: DbSession) -> RoutineSet:
    """Replaces a target. Workouts already started keep theirs."""
    target = session.get(RoutineSet, set_id)
    if target is None:
        raise _notFound("Set")
    problem = weightProblem(target.routine_exercise.exercise.load, body.target_weight_kg)
    if problem is not None:
        raise _unprocessable(problem)
    target.target_amount = body.target_amount
    target.target_weight_kg = body.target_weight_kg
    session.commit()
    return target


@router.get("/exercises", summary="Exercises with a finished workout", response_model=list[ExerciseOut])
def getExercises(session: DbSession) -> list[Exercise]:
    """Exercises that have a result in a finished workout, by name."""
    withResult = (
        select(WorkoutExercise.exercise_id)
        .join(WorkoutExercise.workout)
        .where(Workout.finished_at.is_not(None), WorkoutExercise.sets.any(WorkoutSet.amount.is_not(None)))
    )
    return list(session.scalars(select(Exercise).where(Exercise.id.in_(withResult)).order_by(Exercise.name)))


@router.get("/exercises/{exercise_id}/history", summary="History of an exercise", response_model=ExerciseHistoryOut)
def getExerciseHistory(exercise_id: int, session: DbSession) -> ExerciseHistoryOut:
    """The finished workouts that have a result for the exercise, oldest first."""
    exercise = session.get(Exercise, exercise_id)
    if exercise is None:
        raise _notFound("Exercise")
    items = session.scalars(
        select(WorkoutExercise)
        .join(WorkoutExercise.workout)
        .where(WorkoutExercise.exercise_id == exercise_id, Workout.finished_at.is_not(None))
        .order_by(Workout.started_at, Workout.id)
    )
    sessions = []
    for item in items:
        done = [workoutSet for workoutSet in item.sets if isDone(exercise.load, workoutSet)]
        if not done:
            continue
        bodyWeight = item.workout.body_weight_kg
        volumes = [setVolume(exercise, workoutSet.amount, workoutSet.weight_kg, bodyWeight) for workoutSet in done]
        maxima = [oneRepMax(exercise, workoutSet.amount, workoutSet.weight_kg, bodyWeight) for workoutSet in done]
        known = [volume for volume in volumes if volume is not None]
        weights = [workoutSet.weight_kg for workoutSet in done if workoutSet.weight_kg is not None and workoutSet.amount]
        sessions.append(
            ExerciseSessionOut(
                workout_id=item.workout_id,
                started_at=item.workout.started_at,
                volume=sum(known) if len(known) == len(done) else None,
                one_rep_max_kg=max((value for value in maxima if value is not None), default=None),
                best_weight_kg=max(weights, default=None),
                note=item.note,
                sets=[SetResultOut.model_validate(workoutSet) for workoutSet in item.sets],
            )
        )
    return ExerciseHistoryOut(exercise=ExerciseOut.model_validate(exercise), sessions=sessions)


@router.patch("/sets/{set_id}", summary="Save the numbers of one set", response_model=WorkoutSetOut)
def saveSet(set_id: int, body: SaveSetIn, session: DbSession) -> WorkoutSet:
    """Stores the fields sent and leaves the others. Sending the same number again changes nothing."""
    workoutSet = session.get(WorkoutSet, set_id)
    if workoutSet is None:
        raise _notFound("Set")
    item = workoutSet.workout_exercise
    _checkOpen(item.workout)
    if "amount" in body.model_fields_set:
        workoutSet.amount = body.amount
    if "weight_kg" in body.model_fields_set:
        problem = weightProblem(item.exercise.load, body.weight_kg) if body.weight_kg is not None else None
        if problem is not None:
            raise _unprocessable(problem)
        workoutSet.weight_kg = body.weight_kg
    if body.skipped is not None:
        workoutSet.setSkipped(body.skipped)
    elif body.amount is not None or body.weight_kg is not None:
        workoutSet.setSkipped(False)
    session.commit()
    return workoutSet


@router.post(
    "/sets", summary="Add a set to an exercise", response_model=list[WorkoutSetOut], status_code=status.HTTP_201_CREATED
)
def postSet(body: AddSetIn, session: DbSession) -> list[WorkoutSet]:
    """Adds a set with the target of the last one, to this workout only. A one-sided exercise gets one per side."""
    item = _getItem(session, body.workout_exercise_id)
    if item.sets[-1].set_number >= MAX_SETS:
        raise _unprocessable(f"An exercise has at most {MAX_SETS} sets.")
    added = addSet(item)
    session.commit()
    return added


@router.patch(
    "/notes/{workout_exercise_id}", summary="Save the note of one exercise", status_code=status.HTTP_204_NO_CONTENT
)
def saveNote(workout_exercise_id: int, body: SaveNoteIn, session: DbSession) -> None:
    """Stores the note; an empty one is removed."""
    item = _getItem(session, workout_exercise_id)
    item.note = (body.note or "").strip() or None
    session.commit()


@router.get(
    "/replacements/{workout_exercise_id}", summary="What can replace an exercise", response_model=AlternativesOut
)
def getReplacements(workout_exercise_id: int, session: DbSession) -> AlternativesOut:
    """The other exercises of its group that are not in the workout, and the routine's own one when it was replaced."""
    group, found = alternatives(session, _getItem(session, workout_exercise_id))
    return AlternativesOut(
        muscles=group.muscles if group is not None else [],
        alternatives=[
            AlternativeOut(
                exercise=ExerciseOut.model_validate(item.exercise),
                rest_sec=item.restSec,
                sets=[SetTargetOut(target_amount=amount, target_weight_kg=weight) for amount, weight in item.targets],
                last_date=item.lastDate,
                original=item.original,
            ) for item in found
        ],
    )


@router.post("/replacements/{workout_exercise_id}", summary="Replace an exercise", response_model=WorkoutOut)
def postReplacement(workout_exercise_id: int, body: ReplaceExerciseIn, session: DbSession) -> WorkoutOut:
    """Puts another exercise in its place, in this workout only, while none of its numbers is entered."""
    item = _getItem(session, workout_exercise_id)
    if hasNumbers(item):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A number of this exercise is entered.")
    chosen = next((other for other in alternatives(session, item)[1] if other.exercise.id == body.exercise_id), None)
    if chosen is None:
        raise _unprocessable("This exercise cannot replace it.")
    replaceExercise(session, item, chosen)
    session.commit()
    return _workoutOut(session, item.workout)


@router.get("", summary="Workouts, latest first", response_model=list[WorkoutSummaryOut])
def getWorkouts(
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[WorkoutSummaryOut]:
    """The open workout, when there is one, has no ``finished_at``."""
    workouts = session.scalars(select(Workout).order_by(Workout.id.desc()).limit(limit).offset(offset))
    return [_summary(workout) for workout in workouts]


@router.post("", summary="Start a workout", response_model=WorkoutOut, status_code=status.HTTP_201_CREATED)
def postWorkout(body: StartWorkoutIn, session: DbSession, conn: OptionalHealth) -> WorkoutOut:
    """Copies the routine's targets and links the plan training.

    Without ``training_id``, the training is the one of the routine's type in the
    active plan's current week, when there is one.
    """
    routine = session.get(Routine, body.routine_id)
    if routine is None:
        raise _notFound("Routine")
    if session.scalar(select(Workout.id).where(Workout.finished_at.is_(None)).limit(1)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Another workout is open.")

    training = None
    if body.training_id is not None:
        training = session.get(Training, body.training_id)
        if training is None:
            raise _notFound("Training")
        if training.training_type is not routine.training_type:
            raise _unprocessable("The routine does not complete this training.")
    elif routine.training_type is not None:
        training = _currentTraining(session, routine.training_type)

    workout = startWorkout(routine, utcNow(), _bodyWeight(conn), training.id if training is not None else None)
    session.add(workout)
    session.commit()
    return _workoutOut(session, workout)


@router.get("/totals", summary="Weight lifted per workout", response_model=list[WorkoutTotalOut])
def getTotals(session: DbSession) -> list[WorkoutTotalOut]:
    """Every finished workout, oldest first."""
    exercises = selectinload(Workout.exercises)
    workouts = session.scalars(
        select(Workout)
        .where(Workout.finished_at.is_not(None))
        .order_by(Workout.started_at, Workout.id)
        .options(exercises.selectinload(WorkoutExercise.sets), exercises.selectinload(WorkoutExercise.exercise))
    )
    return [
        WorkoutTotalOut(workout_id=workout.id, started_at=workout.started_at, total_weight_kg=totalWeight(workout))
        for workout in workouts
    ]


@router.get("/{workout_id}", summary="One workout", response_model=WorkoutOut)
def getWorkout(workout_id: int, session: DbSession) -> WorkoutOut:
    """The workout with its targets, results and last results."""
    return _workoutOut(session, _getWorkout(session, workout_id))


@router.post("/{workout_id}/finish", summary="Finish a workout", response_model=FinishedWorkoutOut)
def finishWorkout(workout_id: int, body: FinishWorkoutIn, session: DbSession) -> FinishedWorkoutOut:
    """Makes the results the next targets, in every routine that has the exercise, and completes the plan training.

    A training already done keeps its completion. For a cross-training, the
    upper-body half is recorded, and the RPE is stored only when that half
    completes the training.
    """
    workout = _getWorkout(session, workout_id)
    _checkOpen(workout)
    if not any(isDone(item.exercise.load, workoutSet) for item in workout.exercises for workoutSet in item.sets):
        raise _unprocessable("No set is entered. Delete the workout instead.")

    done = [item.exercise_id for item in workout.exercises]
    changed = storeResults(
        workout, session.scalars(select(RoutineExercise).where(RoutineExercise.exercise_id.in_(done)))
    )

    training = session.get(Training, workout.training_id) if workout.training_id is not None else None
    if training is not None and training.completion is None:
        if training.training_type is TrainingType.LEG_DAY:
            training.completion = TrainingCompletion(completed_at=utcNow(), rpe=body.rpe)
        elif not halfDone(training, HalfType.UPPER_BODY):
            completeHalf(training, HalfType.UPPER_BODY, rpe=body.rpe)

    workout.finished_at = utcNow()
    session.commit()
    return FinishedWorkoutOut(workout=_workoutOut(session, workout), targets_changed=changed)


@router.delete("/{workout_id}", summary="Delete a workout", status_code=status.HTTP_204_NO_CONTENT)
def deleteWorkout(workout_id: int, session: DbSession) -> None:
    """Deletes the workout. Targets it changed and the training it completed stay as they are."""
    session.delete(_getWorkout(session, workout_id))
    session.commit()
