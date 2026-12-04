"""Evaluate counter v2 with the dev/test split.  Usage (from repcounter/): python -m analysis.evaluate_v2"""
from __future__ import annotations

from .counter_v2 import count_reps_v2, profile_for
from .evaluate import main as _main


def counter(s):
    r = count_reps_v2(s.df, profile=profile_for(s.exercise, s.meta.get("mount")))
    return r.count, "pca", r.period_s


def main(write: bool = True):
    return _main(write=write, counter=counter, tag="v2")


if __name__ == "__main__":
    main()
