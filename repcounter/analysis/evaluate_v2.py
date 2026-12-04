"""Evaluate counter v2 with the dev/test split.  Usage (from repcounter/): python -m analysis.evaluate_v2"""
from __future__ import annotations

from .counter_v2 import DEFAULT_V2, PROFILES_V2, count_reps_v2
from .evaluate import main as _main


def counter(s):
    r = count_reps_v2(s.df, profile=PROFILES_V2.get(s.exercise, DEFAULT_V2))
    return r.count, "pca", r.period_s


def main(write: bool = True):
    return _main(write=write, counter=counter, tag="v2")


if __name__ == "__main__":
    main()
