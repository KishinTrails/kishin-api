"""
``kishin routine`` — workout routines, imported from a local JSON file.

    kishin routine import upper.json
    kishin routine import upper.json --replace
    kishin routine list
    kishin routine show 1
    kishin routine export 1 > upper.json
    kishin routine delete 1 --yes

The file format is described in ``kishin_trails/routine_file.py``. Routines are
personal data: keep the file outside the repositories.

Finishing a workout makes its results the targets stored in the database. To
change a routine and keep those targets, export it, edit the file and import it
with ``--replace``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import select
from sqlalchemy.orm import Session

from kishin_trails.database import Base
from kishin_trails.routine_file import (
    RoutineFileError,
    deleteUnusedExercises,
    readRoutineFile,
    routineData,
    storeRoutine,
)
from kishin_trails.workout import Routine
from kishin_trails.workout_types import MeasureType

from .common import fail, openSession

app = typer.Typer(help="Workout routines.", no_args_is_help=True)

RoutineId = Annotated[int, typer.Argument(help="Routine id")]


@app.callback()
def createTables() -> None:
    """Workout routines.

    Every command first creates the tables that are missing, as the server does
    at startup.
    """
    with openSession() as session:
        Base.metadata.create_all(bind=session.get_bind())


def _routine(session: Session, routineId: int) -> Routine:
    routine = session.get(Routine, routineId)
    if routine is None:
        fail(f"No routine {routineId}.")
        raise typer.Exit(code=1)
    return routine


@app.command("import")
def importRoutine(
    file: Annotated[Path, typer.Argument(help="Routine file (JSON)", exists=True, dir_okay=False)],
    replace: Annotated[
        bool, typer.Option("--replace", help="Replace the routine of the same name, targets included")
    ] = False,
) -> None:
    """Import a routine."""
    with openSession() as session:
        try:
            routine = storeRoutine(session, readRoutineFile(file), replace)
        except RoutineFileError as error:
            session.rollback()
            for problem in error.problems:
                typer.secho(f"[ERROR] {problem}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from error
        session.commit()
        typer.secho(
            f"[OK] Routine {routine.id} ({routine.name!r}, {len(routine.exercises)} exercises) stored.",
            fg=typer.colors.GREEN,
        )


@app.command("list")
def listRoutines() -> None:
    """List the routines."""
    with openSession() as session:
        routines = session.scalars(select(Routine).order_by(Routine.id)).all()
        if not routines:
            typer.echo("No routines.")
            return
        for routine in routines:
            completes = f", completes {routine.training_type.value}" if routine.training_type else ""
            typer.echo(f"{routine.id:>3}  {routine.name}  ({len(routine.exercises)} exercises{completes})")


@app.command("show")
def showRoutine(routineId: RoutineId) -> None:
    """Show a routine's exercises and current targets."""
    with openSession() as session:
        routine = _routine(session, routineId)
        typer.echo(routine.name)
        for item in routine.exercises:
            exercise = item.exercise
            unit = "" if exercise.measure is MeasureType.REPS else " s"
            sets = ", ".join(
                f"{target.target_amount}{unit}"
                + (f" x {target.target_weight_kg:g} kg" if target.target_weight_kg is not None else "")
                for target in item.sets
            )
            details = [exercise.load.value.lower()]
            if exercise.per_dumbbell:
                details.append("per dumbbell")
            if exercise.one_sided:
                details.append("each side")
            typer.echo(f"  {item.position}. {exercise.name} ({', '.join(details)}, rest {item.rest_sec} s): {sets}")


@app.command("export")
def exportRoutine(routineId: RoutineId) -> None:
    """Print a routine with its current targets, in the file format."""
    with openSession() as session:
        typer.echo(json.dumps(routineData(_routine(session, routineId)), indent=2, ensure_ascii=False))


@app.command("delete")
def deleteRoutine(
    routineId: RoutineId,
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask for confirmation")] = False,
) -> None:
    """Delete a routine; its workouts stay."""
    with openSession() as session:
        routine = _routine(session, routineId)
        if not yes:
            typer.confirm(f"Delete routine {routine.id} ({routine.name!r})? Its workouts stay.", abort=True)
        session.delete(routine)
        session.flush()
        deleteUnusedExercises(session)
        session.commit()
        typer.secho(f"[OK] Routine {routineId} deleted.", fg=typer.colors.GREEN)
