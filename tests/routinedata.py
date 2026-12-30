"""
Made-up workout routines for the tests, in the file format of
kishin_trails/routine_file.py.
"""

from __future__ import annotations


def upperRoutine() -> dict:
    """Completes cross-training: per dumbbell, one-sided, assisted and timed exercises."""
    return {
        "name": "Example Upper Body",
        "completes": "CROSS_TRAINING",
        "exercises": [
            {
                "name": "Example Press", "load": "WEIGHTED", "per_dumbbell": True, "rest_sec": 90,
                "sets": [{"reps": 10, "weight_kg": 20}, {"reps": 8, "weight_kg": 22.5}],
            },
            {
                "name": "Example Row", "load": "WEIGHTED", "one_sided": True, "rest_sec": 60,
                "sets": [{"reps": 10, "weight_kg": 15}],
            },
            {
                "name": "Example Pull-up", "load": "ASSISTED", "rest_sec": 120,
                "sets": [{"reps": 8, "weight_kg": -20}],
            },
            {"name": "Example Plank", "load": "BODYWEIGHT", "rest_sec": 45, "sets": [{"seconds": 45}]},
        ],
    }


def exerciseGroups() -> dict:
    """Two groups, in the format of kishin_trails/group_file.py: presses, and pulls of the three kinds."""
    return {
        "groups": [
            {
                "name": "Example Presses",
                "muscles": ["chest", "triceps"],
                "exercises": [
                    "Example Press",
                    {
                        "name": "Example Machine Press", "load": "WEIGHTED", "rest_sec": 75,
                        "sets": [{"reps": 12, "weight_kg": 40}],
                    },
                ],
            },
            {
                "name": "Example Pulls",
                "muscles": ["back"],
                "exercises": [
                    "Example Pull-up",
                    "Example Row",
                    {
                        "name": "Example Cable Row", "load": "WEIGHTED", "one_sided": True, "rest_sec": 60,
                        "sets": [{"reps": 12, "weight_kg": 10}, {"reps": 10, "weight_kg": 12.5}],
                    },
                    {
                        "name": "Example Chin-up", "load": "ASSISTED", "rest_sec": 120,
                        "sets": [{"reps": 6, "weight_kg": -25}],
                    },
                ],
            },
        ]
    }


def lowerRoutine() -> dict:
    """Completes leg day: one weighted exercise."""
    return {
        "name": "Example Lower Body",
        "completes": "LEG_DAY",
        "exercises": [
            {"name": "Example Squat", "load": "WEIGHTED", "rest_sec": 120, "sets": [{"reps": 10, "weight_kg": 40}]}
        ],
    }
