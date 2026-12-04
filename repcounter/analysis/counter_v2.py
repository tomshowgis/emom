"""Rep counter v2: local tempo + per-cycle features and gates (offline).

Changes against baseline.py, each motivated by a failure seen on recordings:

1. Local tempo. The baseline estimates one period for the whole set, so a set that
   changes tempo half-way is counted wrong. Here the period is tracked over time
   (rep counting is pitch tracking at 0.1-2 Hz): for every moment and every candidate
   period L we correlate the last L seconds with the next L seconds; the shortest L
   that is nearly as good as the best one wins.
2. Tempo normalisation. The signal is resampled so that every local period becomes
   one unit ("warping"); the proven narrow band-pass + extrema logic then runs at
   constant tempo.
3. Per-cycle features, compared with the neighbouring cycles instead of the whole set
   (fast reps have larger accelerations than slow ones):
   - amplitude relative to the neighbours;
   - SHAPE = similarity of the cycle's six-axis waveform (acc + gyro, tempo-normalised)
     to its most similar other cycles. Real reps repeat each other (0.8-1.0 on the
     recordings); getting down into a plank, standing up, flipping the bell, putting
     it down do not (0.1-0.5). This replaced the hand-made rotation rule of the baseline;
   - pose (mean acceleration vector over the cycle) and rotation ratio are kept as
     optional gates, off by default.
4. Optional second pass (passes=2): recompute the principal direction inside the span of
   accepted cycles and extend the tempo from inside the set to its edges. On DEV it was
   not better than one pass (43/45 vs 44/45 sets), so the default is one pass.

The candidate table returned in Result.cycles is the starting point for stage 2b
(classifier "rep / not a rep" on the same features).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, find_peaks, medfilt

SPC = 40  # samples per cycle in the tempo-normalised domain


@dataclass
class ProfileV2:
    period_min: float = 0.7      # s, fastest plausible full rep (1.0 s cut off fast curls and rows on DEV)
    period_max: float = 8.0      # s, slowest plausible full rep
    # Gate values chosen 2026-12-04 on the DEV split only, from the middle of the stable range
    # (sim_min 0.4-0.5, amp_ratio 0.45-0.55, sim_k 1-2 all gave 43-45 of 45 sets), not the best single point.
    amp_ratio: float = 0.5       # cycle amplitude >= this * median of the neighbouring cycles
    sim_min: float = 0.45        # six-axis waveform similarity to the sim_k-th most similar other cycle
    sim_k: int = 1
    neighbours: int = 6          # cycles used for local references
    tempo_matched_ref: bool = True   # compare amplitude with neighbours of similar local tempo
    strong_ratio: float = 0.2    # candidates below this fraction of the typical amplitude are ripples, never references
    tempo_norm_amp: bool = False # alternative tried on DEV: judge amplitude also as amp*T^2; let lead-in bumps through
    # Posture excursion: largest angle, within the cycle, between the smoothed gravity direction
    # and the posture of the set. Kneeling down to a push-up or standing up tilts the chest by
    # 40-70 deg, a push-up rep by 12-22 deg. Judged against the neighbouring cycles, so exercises
    # that rotate the device in every rep (curl, swing, halo) are not affected.
    use_excursion: bool = False  # on only for body-worn mounts, see MOUNT_PROFILES
    exc_mult: float = 1.6        # allowed excursion = exc_mult * median of neighbours + exc_add
    exc_add: float = 10.0        # degrees
    use_pose: bool = False
    pose_max: float = 3.5        # m/s^2, distance of the cycle's mean acceleration to its pose_k-th most similar cycle
    pose_k: int = 2
    use_gyro: bool = False
    gyro_ratio: tuple[float, float] = (0.3, 2.5)   # cycle max|gyro| within these multiples of the neighbours


DEFAULT_V2 = ProfileV2()
# Per-exercise overrides. Empty on purpose: on the DEV split one generic tempo range
# (0.7-8 s) scored 45/47 sets, the hand-set per-exercise ranges 43/47. The ranges had been
# guessed from October's normal-tempo sets and were too narrow for a fast curl + press.
# The period tracker separates a full rep from its sub-movements on its own.
PROFILES_V2: dict[str, ProfileV2] = {}

# Per-mount settings. On the body the torso orientation tells the exercise posture from getting
# into it (user 2026-12-04: "start, kneel down, push-ups, stand up, stop"), so the posture
# excursion gate is on. On the kettlebell it is off: the reps next to a bell flip overlap the
# flip and were rejected (DEV: 4 press sets went from correct to -2).
MOUNT_PROFILES: dict[str, ProfileV2] = {
    "chest": ProfileV2(use_excursion=True),
    "wrist": ProfileV2(use_excursion=True),
    "belt": ProfileV2(use_excursion=True),
}


def profile_for(exercise: str, mount: str | None) -> ProfileV2:
    return PROFILES_V2.get(exercise) or MOUNT_PROFILES.get(mount or "", DEFAULT_V2)


@dataclass
class ResultV2:
    count: int
    period_s: float                      # median local period over counted cycles
    peak_times: list[float]
    cycles: pd.DataFrame = field(repr=False, default=None)      # one row per candidate peak with features and verdict
    period_track: np.ndarray = field(repr=False, default=None)  # local period per sample [s]
    signal: np.ndarray = field(repr=False, default=None)        # broad-band PCA signal (time domain)


def _bandpass(x, fs, lo, hi):
    lo = max(lo, 0.05)
    hi = min(hi, fs / 2 * 0.95)
    b, a = butter(2, [lo / (fs / 2), hi / (fs / 2)], btype="band")
    return filtfilt(b, a, x, axis=0)


def _pick_period(r: np.ndarray, lags: np.ndarray, min_lag: int, k_first: float, c_min: float) -> float:
    """McLeod pitch method: key maxima = highest point of each positive lobe that follows a
    negative stretch; take the first key maximum that reaches k_first * the best one."""
    keys, seen_neg, best = [], False, -1
    for i, v in enumerate(r):
        if np.isnan(v):
            break
        if v < 0:
            if best >= 0:
                keys.append(best)
            seen_neg, best = True, -1
        elif seen_neg and (best < 0 or v > r[best]):
            best = i
    if best >= 0 and best < len(r) - 1 and not np.isnan(r[best + 1]):   # last lobe only if its top is inside the range
        keys.append(best)
    keys = [i for i in keys if lags[i] >= min_lag]
    if not keys:
        return np.nan
    top = max(r[i] for i in keys)
    if top < c_min:
        return np.nan
    for i in keys:
        if r[i] >= k_first * top:
            return float(lags[i])
    return np.nan


def local_period_track(y: np.ndarray, fs: float, pmin: float, pmax: float, hop_s: float = 0.25,
                       n_lags: int = 64, k_first: float = 0.85, c_min: float = 0.4, smooth_s: float = 3.0) -> np.ndarray:
    """Period [s] per sample.

    r(t, L) = 2*sum(x[j]*x[j+L]) / sum(x[j]^2 + x[j+L]^2) over pairs centred at t, spanning
    1.5*L (at least 2 s). No mean removal inside the window: a slow trend then gives a
    negative value instead of a false "period". Lags start below pmin so that the dip
    before the first true maximum is visible; maxima below pmin are not accepted.
    """
    n = len(y)
    lags = np.unique(np.round(np.geomspace(0.35 * pmin, pmax, n_lags) * fs).astype(int))
    lags = lags[(lags >= 2) & (lags * 2 < n)]
    if len(lags) == 0:
        return np.full(n, pmin)
    hop = max(1, int(hop_s * fs))
    centers = np.arange(0, n, hop)
    R = np.full((len(centers), len(lags)), np.nan)
    for li, L in enumerate(lags):
        prod = np.concatenate(([0.0], np.cumsum(y[:-L] * y[L:])))
        sq = np.concatenate(([0.0], np.cumsum(y[:-L] ** 2 + y[L:] ** 2)))
        W = int(max(1.5 * L, 2.0 * fs))
        j0 = np.clip(centers - W // 2 - L // 2, 0, n - L)
        j1 = np.clip(centers + W // 2 - L // 2, 0, n - L)
        enough = (j1 - j0) >= max(L, W // 2)
        den = sq[j1] - sq[j0]
        with np.errstate(divide="ignore", invalid="ignore"):
            r = 2.0 * (prod[j1] - prod[j0]) / den
        R[:, li] = np.where(enough & (den > 1e-12), r, np.nan)
    min_lag = int(round(pmin * fs))
    track = np.array([_pick_period(R[ci], lags, min_lag, k_first, c_min) for ci in range(len(centers))]) / fs
    valid = ~np.isnan(track)
    if not valid.any():
        return np.full(n, np.sqrt(pmin * pmax))
    idx = np.arange(len(track))
    track = np.interp(idx, idx[valid], track[valid])            # fill gaps / edges with the nearest estimates
    k = int(round(smooth_s / hop_s)) | 1
    if len(track) > k >= 3:
        track = np.exp(medfilt(np.log(track), kernel_size=k))
    return np.interp(np.arange(n), centers, track)


def _local_ref(values: np.ndarray, pos: np.ndarray, k: int, eligible: np.ndarray,
               tempo: np.ndarray | None = None, tempo_tol: float = 0.35) -> np.ndarray:
    """For each candidate: median of `values` among its k nearest eligible candidates.

    With `tempo` given, only neighbours with a similar local period (within exp(+-tempo_tol))
    are used, as long as at least two exist: slow reps are then compared with slow reps and
    fast with fast, because the same movement done faster has larger accelerations.
    """
    el = np.flatnonzero(eligible)
    if len(el) == 0:
        return np.full(len(values), np.median(values))
    ref = np.empty(len(values))
    for i in range(len(values)):
        cand = el
        if tempo is not None:
            same = el[np.abs(np.log(tempo[el] / tempo[i])) <= tempo_tol]
            if len(same[same != i]) >= 2:
                cand = same
        near = cand[np.argsort(np.abs(pos[cand] - pos[i]))[:k]]
        ref[i] = np.median(values[near])
    return ref


def _kth_nearest_dist(P: np.ndarray, eligible: np.ndarray, k: int) -> np.ndarray:
    """Distance from each row of P to its k-th nearest *other* eligible row (pose similarity).

    A real rep has several cycles with the same pose (also in alternating exercises, where
    left and right cycles form two groups); a lead-in or lead-out has none.
    """
    el = np.flatnonzero(eligible)
    out = np.full(len(P), np.inf)
    for i in range(len(P)):
        others = el[el != i]
        if len(others) == 0:
            out[i] = 0.0
            continue
        d = np.sort(np.linalg.norm(P[others] - P[i], axis=1))
        out[i] = d[min(k, len(d)) - 1]
    return out


def _kth_best_sim(S: np.ndarray, eligible: np.ndarray, k: int) -> np.ndarray:
    """k-th highest cosine similarity of each unit-norm row of S to the *other* eligible rows."""
    el = np.flatnonzero(eligible)
    out = np.zeros(len(S))
    for i in range(len(S)):
        others = el[el != i]
        if len(others) == 0:
            continue
        d = np.sort(S[others] @ S[i])[::-1]
        out[i] = d[min(k, len(d)) - 1]
    return out


def _extrema_features(zw, tw, Xw, df, T, prof, sign, fs=100.0):
    """Candidates = peaks of sign*zw in the warped domain, with per-cycle features."""
    s = sign * zw
    pk, _ = find_peaks(s, distance=int(0.6 * SPC), prominence=1e-9)
    if len(pk) == 0:
        return pd.DataFrame()
    acc = df[["ax", "ay", "az"]].values
    gmag = np.sqrt(df["gx"].values ** 2 + df["gy"].values ** 2 + df["gz"].values ** 2)
    t = df["t_s"].values
    half = SPC // 2
    rows, segs = [], []
    for p in pk:
        tc = tw[p]
        Tl = float(np.interp(tc, t, T))
        i0, i1 = np.searchsorted(t, [tc - Tl / 2, tc + Tl / 2])
        i0, i1 = max(0, i0), min(len(t), max(i1, i0 + 2))
        lo = s[max(0, p - SPC):p + SPC + 1].min()            # deepest point within one cycle each side
        rows.append({"t": tc, "w": p, "T": Tl, "height": s[p], "amp": s[p] - lo,
                     "pose_x": acc[i0:i1, 0].mean(), "pose_y": acc[i0:i1, 1].mean(), "pose_z": acc[i0:i1, 2].mean(),
                     "gyro_max": gmag[i0:i1].max()})
        seg = np.zeros((2 * half, Xw.shape[1]))               # one tempo-normalised cycle, six axes
        a0, b0 = p - half, p + half
        lo_i, hi_i = max(a0, 0), min(b0, len(Xw))
        seg[lo_i - a0:hi_i - a0] = Xw[lo_i:hi_i]
        v = seg.ravel()
        nv = np.linalg.norm(v)
        segs.append(v / nv if nv > 0 else v)
    c = pd.DataFrame(rows)
    amp = c["amp"].values
    # The same range of motion done twice as fast gives four times the acceleration, while a
    # signal that comes from tilting the device in gravity does not depend on tempo at all.
    # So amplitude is judged on both scales (raw, and tempo-normalised amp*T^2) and the more
    # favourable one counts; otherwise slow reps after fast ones look "too small".
    amp_n = amp * c["T"].values ** 2
    pos = c["w"].values.astype(float)

    def _strong(a):
        return a >= prof.strong_ratio * np.median(np.sort(a)[len(a) // 2:])

    strong = (_strong(amp) | _strong(amp_n)) if prof.tempo_norm_amp else _strong(amp)   # ignore ripples in references
    # shape: the cycle must look like at least sim_k other strong cycles
    c["sim"] = _kth_best_sim(np.array(segs), strong, prof.sim_k)
    ok_sim = c["sim"].values >= prof.sim_min
    base = strong & ok_sim
    if base.sum() < 3:
        base = strong
    tempo = c["T"].values if prof.tempo_matched_ref else None
    c["amp_ratio"] = amp / np.maximum(_local_ref(amp, pos, prof.neighbours, base, tempo), 1e-9)
    if prof.tempo_norm_amp:
        c["amp_ratio"] = np.maximum(c["amp_ratio"].values,
                                    amp_n / np.maximum(_local_ref(amp_n, pos, prof.neighbours, base), 1e-9))
    ok_amp = c["amp_ratio"].values >= prof.amp_ratio
    P = c[["pose_x", "pose_y", "pose_z"]].values
    c["pose_dist"] = _kth_nearest_dist(P, base, prof.pose_k)
    ok_pose = (c["pose_dist"].values <= prof.pose_max) if prof.use_pose else np.ones(len(c), bool)
    g = c["gyro_max"].values
    c["gyro_ratio"] = g / np.maximum(_local_ref(g, pos, prof.neighbours, base), 1e-6)
    ok_gyro = ((c["gyro_ratio"].values >= prof.gyro_ratio[0]) & (c["gyro_ratio"].values <= prof.gyro_ratio[1])
               if prof.use_gyro else np.ones(len(c), bool))
    # posture excursion, relative to the posture during the provisionally accepted cycles
    prov = ok_sim & ok_amp & ok_pose & ok_gyro
    exc = np.zeros(len(c))
    ok_exc = np.ones(len(c), bool)
    if prof.use_excursion and prov.sum() >= 3:
        k = max(3, int(0.5 * fs))
        ker = np.ones(k) / k
        g = np.column_stack([np.convolve(acc[:, j], ker, mode="same") for j in range(3)])
        inside = np.zeros(len(t), bool)
        spans = []
        for tc, Tl in zip(c["t"].values, c["T"].values):
            i0, i1 = np.searchsorted(t, [tc - Tl / 2, tc + Tl / 2])
            spans.append((max(0, i0), min(len(t), max(i1, i0 + 2))))
        for (i0, i1), ok_i in zip(spans, prov):
            if ok_i:
                inside[i0:i1] = True
        u = np.median(g[inside], axis=0)
        u = u / (np.linalg.norm(u) + 1e-9)
        ang = np.degrees(np.arccos(np.clip((g @ u) / (np.linalg.norm(g, axis=1) + 1e-9), -1.0, 1.0)))
        exc = np.array([ang[i0:i1].max() for i0, i1 in spans])
        ref = _local_ref(exc, pos, prof.neighbours, prov)
        ok_exc = exc <= prof.exc_mult * ref + prof.exc_add
    c["exc"] = exc
    c["ok_sim"], c["ok_amp"], c["ok_pose"], c["ok_gyro"], c["ok_exc"] = ok_sim, ok_amp, ok_pose, ok_gyro, ok_exc
    c["ok"] = prov & ok_exc
    c["kind"] = "peak" if sign > 0 else "trough"
    return c


def _one_pass(df, fs, prof, y, T):
    """Warp to constant tempo, find candidate extrema, compute features and gates, count."""
    t = df["t_s"].values
    phi = np.concatenate(([0.0], np.cumsum(1.0 / (T[1:] * fs))))
    grid = np.arange(0.0, phi[-1], 1.0 / SPC)
    if len(grid) < 3 * SPC:
        return 0, pd.DataFrame()
    tw = np.interp(grid, phi, t)
    b, a = butter(2, [0.5 / (SPC / 2), 1.6 / (SPC / 2)], btype="band")
    zw = filtfilt(b, a, np.interp(tw, t, y))
    X = _bandpass(df[["ax", "ay", "az", "gx", "gy", "gz"]].values.astype(float), fs, 1 / prof.period_max, 1 / prof.period_min)
    X[:, 3:] *= X[:, :3].std() / (X[:, 3:].std() + 1e-9)       # gyro on the accelerometer's scale
    Xw = np.column_stack([np.interp(tw, t, X[:, j]) for j in range(X.shape[1])])
    peaks = _extrema_features(zw, tw, Xw, df, T, prof, +1, fs)
    troughs = _extrema_features(zw, tw, Xw, df, T, prof, -1, fs)
    if not len(peaks) and not len(troughs):
        return 0, pd.DataFrame()
    cycles = pd.concat([peaks, troughs], ignore_index=True).sort_values("w").reset_index(drop=True)
    # A full rep needs a peak and a trough. Count min(peaks, troughs) inside every run of
    # consecutive accepted extrema (a pause splits the set into runs), so a lone extra peak
    # in one run and a lone extra trough in another do not cancel out.
    count = 0
    acc = cycles[cycles["ok"]]
    run_id = (acc["w"].diff().fillna(0) > 2.5 * SPC).cumsum()
    for _, run in acc.groupby(run_id):
        count += min(int((run["kind"] == "peak").sum()), int((run["kind"] == "trough").sum()))
    return count, cycles


def pca_signal(df: pd.DataFrame, fs: float, pmin: float, pmax: float, span: tuple[float, float] | None = None) -> np.ndarray:
    """Band-limited accelerometer projected on its main direction (estimated inside `span` if given)."""
    X = _bandpass(df[["ax", "ay", "az"]].values.astype(float), fs, 1 / pmax, 1 / pmin)
    X = X - X.mean(axis=0)
    ref = X
    if span is not None:
        t = df["t_s"].values
        m = (t >= span[0]) & (t <= span[1])
        if m.sum() > 50:
            ref = X[m] - X[m].mean(axis=0)
    _, _, vt = np.linalg.svd(ref, full_matrices=False)
    return X @ vt[0]


def count_reps_v2(df: pd.DataFrame, fs: float = 100.0, profile: ProfileV2 = DEFAULT_V2, passes: int = 1) -> ResultV2:
    t = df["t_s"].values
    y = pca_signal(df, fs, profile.period_min, profile.period_max)
    T = local_period_track(y, fs, profile.period_min, profile.period_max)
    count, cycles = _one_pass(df, fs, profile, y, T)
    for _ in range(passes - 1):
        acc = cycles[cycles["ok"]] if len(cycles) else cycles
        if len(acc) < 4:
            break
        t0, t1 = float(acc["t"].min()), float(acc["t"].max())
        Tm = float(acc["T"].median())
        y = pca_signal(df, fs, profile.period_min, profile.period_max, span=(t0 - Tm / 2, t1 + Tm / 2))
        T = local_period_track(y, fs, profile.period_min, profile.period_max)
        # tempo at the edges comes from inside the set (one period inside the accepted span)
        inner = (t >= t0) & (t <= t1)
        if inner.sum() > 10:
            first = float(np.median(T[(t >= t0) & (t <= t0 + 2 * Tm)])) if ((t >= t0) & (t <= t0 + 2 * Tm)).any() else Tm
            last = float(np.median(T[(t >= t1 - 2 * Tm) & (t <= t1)])) if ((t >= t1 - 2 * Tm) & (t <= t1)).any() else Tm
            T = T.copy()
            T[t < t0] = first
            T[t > t1] = last
        count, cycles = _one_pass(df, fs, profile, y, T)
    okp = cycles[(cycles["ok"]) & (cycles["kind"] == "peak")] if len(cycles) else cycles
    period = float(okp["T"].median()) if len(okp) else float(np.median(T))
    return ResultV2(count, period, list(okp["t"]) if len(okp) else [], cycles, T, y)
