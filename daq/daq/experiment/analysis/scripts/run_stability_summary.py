"""run_stability_summary: HV/env/trigger-rate series across stable chunks (§12.2)."""

from __future__ import annotations

import math

import uproot

from .common import branch_names, to_lists, tree_paths


def _downsampled(timestamps: list, values: list, max_points: int):
    if not values:
        return [], []
    stride = max(1, math.ceil(len(values) / max(1, int(max_points))))
    return timestamps[::stride], values[::stride]


def run(files: list[str], params: dict | None = None) -> dict:
    params = params or {}
    max_points = int(params.get("max_points", 1000))
    bucket_seconds = float(params.get("bucket_seconds", 60.0))

    samples: list[tuple[int, list, list, list, list]] = []  # ts, vmon, imon, vcorr, env
    event_timestamps: list[int] = []

    for path in files:
        with uproot.open(path) as root_file:
            for name in tree_paths(root_file):
                tree = root_file[name]
                branches = branch_names(tree)
                if name.endswith("hv_monitoring") and "timestamp_ms" in branches:
                    wanted = [b for b in ("hv_vmon", "hv_imon", "hv_vcorr", "env_values") if b in branches]
                    arrays = tree.arrays(["timestamp_ms", *wanted])
                    timestamps = to_lists(arrays["timestamp_ms"])
                    cols = {b: to_lists(arrays[b]) for b in wanted}
                    for idx, ts in enumerate(timestamps):
                        samples.append(
                            (
                                int(ts),
                                cols.get("hv_vmon", [[]] * len(timestamps))[idx],
                                cols.get("hv_imon", [[]] * len(timestamps))[idx],
                                cols.get("hv_vcorr", [[]] * len(timestamps))[idx],
                                cols.get("env_values", [[]] * len(timestamps))[idx],
                            )
                        )
                elif name.endswith("events") and "timestamp_ms" in branches:
                    event_timestamps.extend(int(t) for t in to_lists(tree["timestamp_ms"].array()))

    samples.sort(key=lambda s: s[0])
    timestamps = [s[0] for s in samples]
    n_channels = max((len(s[1]) for s in samples), default=0)

    channels = []
    for channel in range(n_channels):
        entry = {"channel": channel}
        for label, col in (("vmon", 1), ("imon", 2), ("vcorr", 3)):
            values = [float(s[col][channel]) if channel < len(s[col]) else float("nan") for s in samples]
            t_ds, v_ds = _downsampled(timestamps, values, max_points)
            entry[label] = {"t_ms": [int(t) for t in t_ds], "v": [float(v) for v in v_ds]}
        channels.append(entry)

    env_t, env_v = _downsampled(timestamps, [list(s[4]) for s in samples], max_points)

    bucket_ms = max(1, int(bucket_seconds * 1000))
    rate_buckets: dict[int, int] = {}
    for ts in event_timestamps:
        rate_buckets[ts // bucket_ms] = rate_buckets.get(ts // bucket_ms, 0) + 1
    if rate_buckets:
        first, last = min(rate_buckets), max(rate_buckets)
        bucket_starts = list(range(first, last + 1))
    else:
        bucket_starts = []
    trigger_rate = {
        "bucket_start_ms": [int(b * bucket_ms) for b in bucket_starts],
        "rate_hz": [rate_buckets.get(b, 0) / bucket_seconds for b in bucket_starts],
        "counts": [int(rate_buckets.get(b, 0)) for b in bucket_starts],
    }

    return {
        "script": "run_stability_summary",
        "files": [str(f) for f in files],
        "n_samples": len(samples),
        "n_events": len(event_timestamps),
        "channels": channels,
        "env": {"t_ms": [int(t) for t in env_t], "values": [[float(x) for x in row] for row in env_v]},
        "trigger_rate": trigger_rate,
    }
