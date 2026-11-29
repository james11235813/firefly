"""Find the moment a flame-out started from temperature readings.

The live detector reports a flame-out only once the temperature is far below its peak, so it is
typically 1-2 s late. This module walks the readings back to the start of the steady fall and is
shared by the live "Find extinguish volume" detector and the offline tools/refine_flameouts.py.
"""
from __future__ import annotations

import numpy as np

TOL_C = 2.0          # a rise smaller than this still counts as "falling" (sensor noise)
MIN_FALL_C = 20.0    # the fall before the detection must be at least this big to trust it
SHELF_S = 0.25
SHELF_RANGE_C = 3.0
SHELF_RISE_C = 1.5   # a burning (low) flame flickers: on a shelf the reading climbs back up at least this much
FROZEN_RANGE_C = 0.05
STEEP_WINDOW_S = 0.12


def find_onset(t, v, t_det: float, t_from: float, min_fall_c: float = MIN_FALL_C) -> int | None:
    """Start of the steady fall that ends at the detection time t_det (None if there is none)."""
    t = np.asarray(t, dtype=float)
    v = np.asarray(v, dtype=float)
    i = int(np.searchsorted(t, t_det, side="right")) - 1
    if i <= 0:
        return None
    end = i
    lo = int(np.searchsorted(t, t_from, side="left"))
    while i > lo and v[i - 1] >= v[i] - TOL_C:
        i -= 1
    # The noise tolerance can carry the walk back across a flat stretch where the flame still
    # flickered at the same level; the flame-out is the LAST moment the reading was at the top.
    top = v[i:end + 1].max()
    i += int(np.flatnonzero(v[i:end + 1] >= top - 1.0)[-1])
    if i >= 2 and v[i] == v[i - 1] == v[i - 2]:
        # The reading sat on an identical value: the camera was at the top of its range (or frozen),
        # so the real fall began at or before the last such frame - the visible fall only starts once
        # the true temperature drops back into range. Don't move later.
        return i if v[i] - v[end] >= min_fall_c else None
    i = max(_steep_start(t, v, i, end), _after_last_shelf(t, v, i, end, min_fall_c))
    if v[i] - v[end] < min_fall_c:
        return None
    return i


def _after_last_shelf(t, v, i, end, min_fall_c):
    """Last moment of the latest 'shelf' (reading steady within 3 degC for 0.25 s) that still
    has at least min_fall_c to fall before the detection: a steady reading means the flame was
    still burning (low). Exactly repeated values are the camera freezing during its shutter
    calibration, not a flame, and are ignored.

    A slow stretch of the cooling curve can look steady too. It is only taken as a burning flame if
    the reading flickers up on it (a rise of SHELF_RISE_C or more) or if the steepest part of the fall
    still comes after it - a cooling wick falls fastest right after the flame dies, never later."""
    best = i
    fresh = np.ones(len(v), bool)
    fresh[1:] = np.abs(np.diff(v)) > 1e-6          # a repeated identical value = frozen camera frame
    t_steep = _steepest_time(t, v, i, end)
    for k in range(i, end + 1):
        stop = int(np.searchsorted(t, t[k] + SHELF_S, side="right"))
        if stop > end or t[stop - 1] - t[k] < SHELF_S * 0.8:
            break
        if not fresh[k]:
            continue
        idx = np.arange(k, stop)[fresh[k:stop]]
        if len(idx) < 4:
            continue
        w = v[idx]
        span = w.max() - w.min()
        if FROZEN_RANGE_C < span <= SHELF_RANGE_C and w.max() - v[end] >= min_fall_c:
            flickers = (w - np.minimum.accumulate(w)).max() >= SHELF_RISE_C   # climbs back up

            before_steepest = t_steep is not None and t[idx[-1]] <= t_steep
            if flickers or before_steepest:
                best = int(idx[np.flatnonzero(w >= w.max() - 1.0)[-1]])
    return best


def _steepest_time(t, v, i, end):
    """Time at which the reading falls fastest (over STEEP_WINDOW_S) between i and end, or None."""
    seg_t, seg_v = t[i:end + 1], v[i:end + 1]
    if len(seg_t) < 4:
        return None
    usable = seg_t + STEEP_WINDOW_S <= seg_t[-1]
    if not usable.any():
        return None
    drop = seg_v - np.interp(seg_t + STEEP_WINDOW_S, seg_t, seg_v)
    return float(seg_t[int(np.argmax(np.where(usable, drop, -np.inf)))])


def _steep_start(t, v, i, end):
    """A dying flame can sit on a low shelf (slowly falling, still burning) before it goes out.

    The cooling curve after flame-out is steepest right at its start, so: find the steepest
    0.12 s drop between i and the detection, walk back while the drop stays at least half as steep
    (the knee), and take the last high reading just before it.
    """
    seg_t, seg_v = t[i:end + 1], v[i:end + 1]
    if len(seg_t) < 4:
        return i
    later = np.interp(seg_t + STEEP_WINDOW_S, seg_t, seg_v)
    drop = seg_v - later
    usable = seg_t + STEEP_WINDOW_S <= seg_t[-1]
    if not usable.any():
        return i
    k = int(np.argmax(np.where(usable, drop, -np.inf)))
    half = drop[k] / 2
    while k > 0 and drop[k - 1] >= half:
        k -= 1
    stop = int(np.searchsorted(seg_t, seg_t[k] + STEEP_WINDOW_S, side="right"))
    window = seg_v[k:max(stop, k + 1)]
    k += int(np.flatnonzero(window >= window.max() - 1.0)[-1])
    return i + k
