"""
Enums of the workout models, kept apart from ``workout.py`` so that code using
them does not register the workout tables on ``Base.metadata``.
"""

import enum


class MeasureType(enum.Enum):
    """What a set of an exercise counts."""

    REPS = "REPS"
    SECONDS = "SECONDS"


class LoadType(enum.Enum):
    """How an exercise is loaded."""

    WEIGHTED = "WEIGHTED"
    BODYWEIGHT = "BODYWEIGHT"
    ASSISTED = "ASSISTED"


class SideType(enum.Enum):
    """The side a set is done on."""

    BOTH = "BOTH"
    LEFT = "LEFT"
    RIGHT = "RIGHT"
