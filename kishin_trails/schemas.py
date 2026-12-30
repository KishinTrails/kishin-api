"""
Pydantic schemas for data validation and serialisation.

Provides request/response models for the API endpoints.
"""

import datetime
from typing import List, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kishin_trails.training_types import TrainingType
from kishin_trails.workout_types import LoadType, MeasureType, SideType

#: Highest repetitions or seconds, and weight, a set accepts: a guard against typing mistakes.
MAX_SET_AMOUNT = 3600
MAX_WEIGHT_KG = 1000


class Token(BaseModel):
    """Schema for the JWT access token response.

    Attributes:
        access_token: The JWT token string.
        token_type: The token type (typically 'bearer').
    """

    access_token: str
    token_type: str


class MapCenterOut(BaseModel):
    """A point in degrees (WGS84)."""

    lat: float
    lon: float


class ClientConfigOut(BaseModel):
    """Settings of this server that the app reads after login.

    Attributes:
        default_center: Where the map opens before the device gives a position
            (DEFAULT_CENTER_LAT, DEFAULT_CENTER_LON).
    """

    default_center: MapCenterOut


class POIBase(BaseModel):
    """Base schema for Point of Interest data.

    Attributes:
        osm_id: OpenStreetMap element ID.
        name: Name of the POI.
        lat: Latitude coordinate.
        lon: Longitude coordinate.
        elevation: Elevation in meters (optional).
    """

    osm_id: int
    name: str | None
    lat: float
    lon: float
    elevation: int | None


class POIOut(POIBase):
    """Schema for POI responses with ORM model support."""
    model_config = ConfigDict(from_attributes=True)


class TileOut(BaseModel):
    """Schema for tile (S2 cell) responses.

    Attributes:
        s2_cell: The S2 cell identifier (hex token).
        tile_type: Type of POI in the tile.
        pois: List of POIs within this tile.
    """

    s2_cell: str
    tile_type: str | None
    pois: List[POIOut] = []

    model_config = ConfigDict(from_attributes=True)


class ExploredTilesOut(BaseModel):
    """Schema for explored tiles response.

    Attributes:
        explored: List of explored S2 cell identifiers (hex tokens).
    """

    explored: List[str]


class NoiseRequest(BaseModel):
    """Request model for noise calculation."""

    cells: List[str]
    scale: int = 50
    octaves: int = 3
    amplitudeDecay: float = 0.5


class NoiseResponse(BaseModel):
    """Response model for single cell noise value."""

    cell: str
    noise: float


class AddExploredTilesRequest(BaseModel):
    """Request model for marking S2 cells as explored.

    Attributes:
        cells: List of S2 cell identifiers (hex tokens).
    """

    cells: List[str]


class SkippedCell(BaseModel):
    """Schema for a cell that was skipped during exploration.

    Attributes:
        cell: The S2 cell identifier.
        reason: Reason for skipping ('invalid' or 'not_found').
    """

    cell: str
    reason: str


class AddExploredTilesResult(BaseModel):
    """Response model for add explored tiles operation.

    Attributes:
        added: List of S2 cell identifiers that were marked as explored.
        skipped: List of cells that were skipped with reasons.
    """

    added: List[str]
    skipped: List[SkippedCell]


# ---------------------------------------------------------------------------
# Athlete data (read-only, from the health-sync database)
#
# Units are metric. GarminDB times are device-local and carry no time zone.
# ---------------------------------------------------------------------------


class ActivitySummaryOut(BaseModel):
    """One Garmin activity in a list.

    ``avg_speed_kmh`` is distance over moving time when Garmin gives no speed.
    """

    model_config = ConfigDict(from_attributes=True)

    activity_id: str
    name: str | None
    sport: str | None
    sub_sport: str | None
    start_time: datetime.datetime | None
    stop_time: datetime.datetime | None
    elapsed_sec: int | None
    moving_sec: int | None
    distance_km: float | None
    ascent_m: float | None
    descent_m: float | None
    avg_hr: int | None
    max_hr: int | None
    calories: int | None
    avg_speed_kmh: float | None
    training_effect: float | None
    anaerobic_training_effect: float | None


class DailyActivitiesOut(BaseModel):
    """Totals of the activities started on one device-local day."""

    model_config = ConfigDict(from_attributes=True)

    date: datetime.date
    count: int
    distance_km: float
    moving_sec: int
    elapsed_sec: int
    ascent_m: float


class HrZoneOut(BaseModel):
    """Time spent in one heart rate zone; ``hr`` is the zone's threshold in bpm."""

    zone: int
    hr: int | None
    time_sec: int | None


class LapOut(BaseModel):
    """One lap of an activity."""

    lap: int
    start_time: datetime.datetime | None
    stop_time: datetime.datetime | None
    elapsed_sec: int | None
    moving_sec: int | None
    distance_km: float | None
    avg_speed_kmh: float | None
    max_speed_kmh: float | None
    avg_hr: int | None
    max_hr: int | None
    avg_cadence: int | None
    max_cadence: int | None
    ascent_m: float | None
    descent_m: float | None
    calories: int | None
    avg_temperature_c: float | None
    hr_zones: List[HrZoneOut]


class RunningDynamicsOut(BaseModel):
    """Running details of an activity (GarminDB's ``steps_activities``)."""

    steps: int | None
    avg_pace_sec_per_km: float | None
    avg_moving_pace_sec_per_km: float | None
    max_pace_sec_per_km: float | None
    avg_steps_per_min: int | None
    max_steps_per_min: int | None
    avg_step_length_mm: float | None
    avg_vertical_ratio_pct: float | None
    avg_vertical_oscillation_mm: float | None
    avg_ground_contact_time_ms: float | None
    vo2_max: float | None


class ActivityDetailOut(ActivitySummaryOut):
    """Every stored field of one activity, with its heart rate zones, running details and laps."""

    description: str | None
    type: str | None
    lap_count: int | None
    device_serial_number: int | None
    self_eval_feel: str | None
    self_eval_effort: str | None
    training_load: float | None
    cycles: float | None
    avg_cadence: int | None
    max_cadence: int | None
    max_speed_kmh: float | None
    avg_rr: float | None
    max_rr: float | None
    avg_temperature_c: float | None
    min_temperature_c: float | None
    max_temperature_c: float | None
    start_lat: float | None
    start_lon: float | None
    stop_lat: float | None
    stop_lon: float | None
    hr_zones_method: str | None
    hr_zones: List[HrZoneOut]
    running: RunningDynamicsOut | None
    laps: List[LapOut]


class LineStringOut(BaseModel):
    """GeoJSON LineString geometry; positions are ``[lon, lat]``."""

    type: Literal["LineString"] = "LineString"
    coordinates: List[List[float]]


class TrackPropertiesOut(BaseModel):
    """Properties of a track feature."""

    activity_id: str
    points: int


class TrackOut(BaseModel):
    """GPS track of an activity as a GeoJSON Feature, readable by Leaflet's ``L.geoJSON``.

    ``bbox`` is ``[min lon, min lat, max lon, max lat]``, or None when the
    activity has no position (a treadmill run).
    """

    type: Literal["Feature"] = "Feature"
    geometry: LineStringOut
    properties: TrackPropertiesOut
    bbox: List[float] | None


class RecordsOut(BaseModel):
    """The records of one activity, one list per field, all lists the same length and in time order.

    ``elapsed_sec`` counts from the first record.
    """

    activity_id: str
    timestamp: List[datetime.datetime | None]
    elapsed_sec: List[float | None]
    distance_km: List[float | None]
    altitude_m: List[float | None]
    hr: List[int | None]
    speed_kmh: List[float | None]
    cadence: List[int | None]
    temperature_c: List[float | None]
    lat: List[float | None]
    lon: List[float | None]


class MeasureDayOut(BaseModel):
    """Withings readings of one calendar day (``TIMEZONE`` setting): the last reading of the day per type.

    The moving averages run over every reading up to that day.
    """

    date: datetime.date
    weight_kg: float | None
    fat_ratio_pct: float | None
    fat_ratio_ema: float | None
    muscle_mass_kg: float | None
    muscle_mass_ema: float | None
    fat_mass_kg: float | None
    fat_free_mass_kg: float | None
    bone_mass_kg: float | None
    hydration_kg: float | None


# ---------------------------------------------------------------------------
# Training plan progression
# ---------------------------------------------------------------------------


class PlanSegmentOut(BaseModel):
    """One segment of a planned run."""

    position: int
    type: str
    duration_sec: int | None
    distance_km: float | None
    rpe_min: int | None
    rpe_max: int | None
    pace_min_km: float | None


class CompletionActivityOut(BaseModel):
    """The Garmin activity that completed a run; None fields when the health database is unavailable."""

    activity_id: str
    name: str | None
    start_time: datetime.datetime | None
    distance_km: float | None
    moving_sec: int | None


class CompletionOut(BaseModel):
    """That a training is done; runs carry the activity and the RPE."""

    completed_at: datetime.datetime
    rpe: int | None
    activity: CompletionActivityOut | None


class TrainingHalfOut(BaseModel):
    """One half of a cross-training, done or not.

    ``completed_at`` is None when the half is not done. ``activity`` is the
    Garmin activity linked to the run, None for a tick by hand.
    """

    half: str
    completed_at: datetime.datetime | None
    activity: CompletionActivityOut | None


class TrainingWorkoutOut(BaseModel):
    """The latest workout started for a gym training."""

    id: int
    routine_name: str
    finished: bool


class PlanTrainingOut(BaseModel):
    """One training of a week, with its targets and its completion."""

    id: int
    position: int
    type: str
    is_tick: bool
    target_distance_km: float | None
    target_duration_sec: int | None
    segments: List[PlanSegmentOut]
    completion: CompletionOut | None
    halves: List[TrainingHalfOut] = Field(description="The run and the upper body of a cross-training; else empty")
    workout: TrainingWorkoutOut | None


class WeekRunningOut(BaseModel):
    """What Garmin recorded as running in one plan week."""

    run_count: int
    run_km: float
    run_moving_sec: int
    longest_run_km: float | None


class PlanWeekOut(BaseModel):
    """One week of the plan, Monday to Sunday."""

    week_number: int
    phase: str
    start: datetime.date
    end: datetime.date
    trainings: List[PlanTrainingOut]
    running: WeekRunningOut | None


class PlanOut(BaseModel):
    """The active plan and its progression.

    ``current_week`` is the week containing today in ``TIMEZONE``; it is below 1
    before the plan starts and above ``week_count`` after it ends.
    ``health_available`` is False when the Garmin parts could not be read.
    """

    plan_id: int
    name: str
    goal_type: str | None
    target_fat_ratio: float | None
    target_muscle_mass_kg: float | None
    start_date: datetime.date
    current_week: int
    week_count: int
    health_available: bool
    weeks: List[PlanWeekOut]


class CompleteTrainingIn(BaseModel):
    """Body of a completion: a Garmin activity and an RPE for a run, at most an RPE for a gym session."""

    activity_id: str | None = None
    rpe: int | None = Field(default=None, ge=1, le=10)


class CompleteHalfIn(BaseModel):
    """Body of a half: a Garmin activity for the run, an RPE when the half completes the cross-training."""

    activity_id: str | None = None
    rpe: int | None = Field(default=None, ge=1, le=10)


class RoutineSetOut(BaseModel):
    """The current target of one set; ``target_amount`` is repetitions or seconds."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    set_number: int
    target_amount: int
    target_weight_kg: float | None


class ExerciseOut(BaseModel):
    """One exercise."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    measure: MeasureType
    load: LoadType
    per_dumbbell: bool
    one_sided: bool


class RoutineExerciseOut(BaseModel):
    """One exercise of a routine, with its targets."""

    model_config = ConfigDict(from_attributes=True)

    position: int
    exercise: ExerciseOut
    rest_sec: int
    sets: List[RoutineSetOut]


class RoutineOut(BaseModel):
    """One routine; ``training_type`` is the plan training its workouts complete."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    training_type: TrainingType | None
    exercises: List[RoutineExerciseOut]


class RoutineTargetIn(BaseModel):
    """A new target for one set."""

    target_amount: int = Field(gt=0, le=MAX_SET_AMOUNT)
    target_weight_kg: float | None = Field(default=None, ge=-MAX_WEIGHT_KG, le=MAX_WEIGHT_KG)


class StartWorkoutIn(BaseModel):
    """The routine to start, and the plan training it counts for when the current week's is not meant."""

    routine_id: int
    training_id: int | None = None


class SaveSetIn(BaseModel):
    """The numbers of one set. A field left out keeps its value; null clears it.

    ``skipped`` true clears both numbers and is sent without them. A number
    entered later, or ``skipped`` false, makes it an ordinary set again.
    """

    amount: int | None = Field(default=None, ge=0, le=MAX_SET_AMOUNT)
    weight_kg: float | None = Field(default=None, ge=-MAX_WEIGHT_KG, le=MAX_WEIGHT_KG)
    skipped: bool | None = None

    @model_validator(mode="after")
    def _checkSkipped(self) -> Self:
        if self.skipped and (self.amount is not None or self.weight_kg is not None):
            raise ValueError("A skipped set has no numbers.")
        return self


class AddSetIn(BaseModel):
    """The exercise of the open workout that gets one more set."""

    workout_exercise_id: int


class ReplaceExerciseIn(BaseModel):
    """The exercise to do instead."""

    exercise_id: int


class SetTargetOut(BaseModel):
    """The target proposed for one set."""

    target_amount: int
    target_weight_kg: float | None


class AlternativeOut(BaseModel):
    """An exercise that can take the place of another one, with the targets it would have.

    ``original`` is True for the routine's own exercise, after a replacement.
    ``last_date`` is the last finished workout with a result for it.
    """

    exercise: ExerciseOut
    rest_sec: int
    sets: List[SetTargetOut]
    last_date: datetime.datetime | None
    original: bool


class AlternativesOut(BaseModel):
    """What can replace an exercise, and the muscles its group targets."""

    muscles: List[str]
    alternatives: List[AlternativeOut]


class SaveNoteIn(BaseModel):
    """The note of one exercise; null or an empty text removes it."""

    note: str | None = Field(max_length=200)


class FinishWorkoutIn(BaseModel):
    """The RPE, when finishing completes a plan training."""

    rpe: int | None = Field(default=None, ge=1, le=10)


class SetResultOut(BaseModel):
    """What was done in one set."""

    model_config = ConfigDict(from_attributes=True)

    set_number: int
    side: SideType
    amount: int | None
    weight_kg: float | None


class WorkoutSetOut(SetResultOut):
    """One set of a workout, with its target."""

    id: int
    target_amount: int
    target_weight_kg: float | None
    skipped: bool


class WorkoutExerciseOut(BaseModel):
    """One exercise of a workout, with the results of the last finished workout that had it.

    ``replaces`` is the name of the routine's exercise it was chosen instead of.
    ``can_replace`` says whether an open workout has an exercise to put in its
    place; it does not look at the numbers entered.
    """

    id: int
    position: int
    exercise: ExerciseOut
    rest_sec: int
    note: str | None
    replaces: str | None
    can_replace: bool
    sets: List[WorkoutSetOut]
    last_date: datetime.datetime | None
    last_note: str | None
    last_sets: List[SetResultOut]


class WorkoutTotalOut(BaseModel):
    """The kilograms lifted in one finished workout: repetitions × weight, added over its sets. Times are UTC."""

    workout_id: int
    started_at: datetime.datetime
    total_weight_kg: float


class WorkoutSummaryOut(BaseModel):
    """One workout in a list; ``sets_done`` counts the sets with every number entered. Times are UTC.

    ``set_count`` leaves out the skipped sets, which ``sets_skipped`` counts.
    ``total_weight_kg`` is repetitions × weight, added over the sets.
    """

    id: int
    routine_name: str
    training_id: int | None
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    sets_done: int
    set_count: int
    sets_skipped: int
    total_weight_kg: float


class WorkoutOut(WorkoutSummaryOut):
    """One workout. ``asks_rpe`` is True when finishing it completes a plan training."""

    body_weight_kg: float | None
    asks_rpe: bool
    exercises: List[WorkoutExerciseOut]


class FinishedWorkoutOut(BaseModel):
    """A finished workout, and how many targets of the routines it changed."""

    workout: WorkoutOut
    targets_changed: int


class ExerciseSessionOut(BaseModel):
    """One exercise in one finished workout.

    ``volume`` is the sum over its sets of repetitions or seconds times weight
    (body weight minus assistance for an assisted exercise), or of the
    repetitions or seconds alone for a bodyweight exercise. It is None when the
    body weight of an assisted exercise is not known. The weight of a pair of
    dumbbells is counted twice in it. ``one_rep_max_kg`` is the best estimate
    over the sets of 1 to 12 repetitions, for one dumbbell of a pair, and
    includes the body weight for an assisted exercise.
    """

    workout_id: int
    started_at: datetime.datetime
    volume: float | None
    one_rep_max_kg: float | None
    best_weight_kg: float | None
    note: str | None
    sets: List[SetResultOut]


class ExerciseHistoryOut(BaseModel):
    """The finished workouts of one exercise, oldest first."""

    exercise: ExerciseOut
    sessions: List[ExerciseSessionOut]
