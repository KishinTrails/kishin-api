"""
``kishin exercises`` — groups of exercises that can replace each other during a
workout, imported from a local JSON file.

    kishin exercises import exercises.json
    kishin exercises list
    kishin exercises export > exercises.json

The file format is described in ``kishin_trails/group_file.py``. The file holds
every group, and importing it replaces the stored ones. Keep it outside the
repositories.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import select
from sqlalchemy.orm import Session

from kishin_trails.database import Base
from kishin_trails.exercise_groups import ExerciseGroup
from kishin_trails.group_file import groupsData, readGroupFile, storeGroups
from kishin_trails.routine_file import RoutineFileError

from .common import openSession

app = typer.Typer(help="Groups of exercises that can replace each other.", no_args_is_help=True)


@app.callback()
def createTables() -> None:
    """Groups of exercises that can replace each other.

    Every command first creates the tables that are missing, as the server does
    at startup.
    """
    with openSession() as session:
        Base.metadata.create_all(bind=session.get_bind())


def _groups(session: Session) -> list[ExerciseGroup]:
    return list(session.scalars(select(ExerciseGroup).order_by(ExerciseGroup.id)))


@app.command("import")
def importGroups(
    file: Annotated[Path, typer.Argument(help="File of groups (JSON)", exists=True, dir_okay=False)],
) -> None:
    """Replace every group with those of a file."""
    with openSession() as session:
        before = {group.name for group in _groups(session)}
        try:
            groups = storeGroups(session, readGroupFile(file))
        except RoutineFileError as error:
            session.rollback()
            for problem in error.problems:
                typer.secho(f"[ERROR] {problem}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1) from error
        session.commit()
        typer.secho(f"[OK] {len(groups)} groups stored.", fg=typer.colors.GREEN)
        removed = sorted(before - {group.name for group in groups})
        if removed:
            typer.echo(f"Removed, not in the file: {', '.join(removed)}")


@app.command("list")
def listGroups() -> None:
    """List the groups with their muscles and exercises."""
    with openSession() as session:
        groups = _groups(session)
        if not groups:
            typer.echo("No groups.")
        for group in groups:
            typer.echo(f"{group.name} ({', '.join(group.muscles)})")
            for item in group.exercises:
                typer.echo(f"  {item.position}. {item.exercise.name}")


@app.command("export")
def exportGroups() -> None:
    """Print the groups in the file format."""
    with openSession() as session:
        typer.echo(json.dumps(groupsData(_groups(session)), indent=2, ensure_ascii=False))
