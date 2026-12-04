"""Development / hold-out split of the recordings.

Rule: tune only on DEV, report on TEST. The split was fixed on 2026-12-04 *before*
any change to the algorithm after the December workout.

- Every recording made outside a plan run (October 2026) is DEV: the baseline was
  already tuned on those sets, so they can no longer serve as a test.
- Plan runs listed in DEV_STEPS contribute the listed steps to DEV and the rest to TEST.
  The December split is stratified by hand so that each exercise and each condition
  (normal / slow / mixed tempo / dirty) appears on both sides where possible.
- Any plan run NOT listed here is TEST in full: every new workout is an
  out-of-sample test first, and is moved to DEV only by editing this file.
"""
from __future__ import annotations

DEV_STEPS: dict[str, set[int]] = {
    # 2026-12-uzupelnienie, 22 sets. DEV: swing normal, squat normal, curl normal, press mixed + dirty,
    # curl+press normal + dirty, push-ups normal + slow, pull-ups normal + slow.
    # TEST: swing slow, curl slow, press mixed + dirty, curl+press mixed + dirty,
    # push-ups normal + dirty, pull-ups normal + dirty.
    "2026-12-04_133706": {1, 2, 3, 5, 7, 8, 9, 10, 15, 16, 19, 20},
}


def split_of(meta: dict) -> str:
    run = meta.get("plan_run")
    if not run:
        return "dev"
    if run in DEV_STEPS:
        return "dev" if int(meta.get("plan_step", -1)) in DEV_STEPS[run] else "test"
    return "test"
