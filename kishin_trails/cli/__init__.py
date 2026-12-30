"""Administration from a shell.

The password of the only account (its username is the setting KISHIN_USERNAME):

    kishin password dev-secrets/KISHIN_PASSWORD_HASH

The database:

    kishin db init
    kishin db stats
    kishin db copy-from-sqlite cache/kishin.db

Importing a recorded trail:

    kishin gpx import activity.gpx

The POI cache:

    kishin cache populate 89c25a221,89c25a223
    kishin cache show 89c25a221

S2/H3/Overpass debugging:

    kishin geo cell 48.85 2.35
    kishin geo info 89c25a221
    kishin geo overpass 89c25a221 --execute

The Perlin noise fog-of-war gate:

    kishin noise cell 89c25a221
    kishin noise search --config perlin_config.json

Training plans, imported from a local JSON file:

    kishin plan import plan.json --start 2026-11-16
    kishin plan show

Workout routines, imported from a local JSON file:

    kishin routine import routine.json
    kishin routine show 1

Groups of exercises that can replace each other during a workout:

    kishin exercises import exercises.json
    kishin exercises list

Reading the health-sync measurement database (read-only):

    kishin health activities --days 30
    kishin health cells 12345678901
    kishin health measures

And the server itself:

    kishin run
    kishin run --reload --port 8001
"""

from __future__ import annotations

from typing import Annotated

import typer

from kishin_trails.config import servingProblems, settings

from . import cache, db, exercises, geo, gpx, health, noise, password, plan, routine
from .common import fail

app = typer.Typer(help="Kishin Trails administration.", no_args_is_help=True)
app.command("password")(password.setPassword)
app.add_typer(db.app, name="db")
app.add_typer(gpx.app, name="gpx")
app.add_typer(cache.app, name="cache")
app.add_typer(geo.app, name="geo")
app.add_typer(noise.app, name="noise")
app.add_typer(health.app, name="health")
app.add_typer(plan.app, name="plan")
app.add_typer(routine.app, name="routine")
app.add_typer(exercises.app, name="exercises")


@app.command("run")
def run(
    host: Annotated[str, typer.Option(help="Address to listen on")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on")] = 8000,
    reload: Annotated[bool, typer.Option("--reload", help="Restart when a source file changes")] = False,
) -> None:
    """Serve the API."""
    problems = servingProblems(settings)
    if problems:
        fail(" ".join(problems))

    # Imported here so the other commands do not pay for uvicorn's import.
    import uvicorn  # pylint: disable=import-outside-toplevel

    uvicorn.run("kishin_trails.main:app", host=host, port=port, reload=reload)
