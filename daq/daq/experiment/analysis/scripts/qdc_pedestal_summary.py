"""qdc_pedestal_summary: per-channel QDC pedestal mean/RMS from ROOT (§12.2)."""

from __future__ import annotations

import statistics

import uproot

from .common import branch_names, fmean, frms, histogram, to_lists, tree_paths


def _noisy_flags(rows: list[dict], threshold) -> None:
    if threshold is not None:
        for row in rows:
            row["noisy"] = bool(row["rms"] > float(threshold))
        return
    by_module: dict[str, list[float]] = {}
    for row in rows:
        by_module.setdefault(row["module"], []).append(row["rms"])
    medians = {m: statistics.median(v) for m, v in by_module.items() if v}
    for row in rows:
        median = medians.get(row["module"], 0.0)
        row["noisy"] = bool(row["rms"] > 0 and (median == 0 or row["rms"] > 3.0 * median))


def _summarise(values_by_key: dict, params: dict) -> list[dict]:
    rows = []
    for (module, channel, range_name), values in sorted(values_by_key.items()):
        rows.append(
            {
                "module": module,
                "channel": int(channel),
                "range": range_name,
                "n": len(values),
                "mean": fmean(values),
                "rms": frms(values),
                "noisy": False,
                "histogram": histogram(values, bins=int(params.get("hist_bins", 50))),
            }
        )
    _noisy_flags(rows, params.get("noisy_rms_threshold"))
    return rows


def _read_pedestal_stats(tree) -> list[dict]:
    arrays = tree.arrays()
    rows = []
    for source, channel, range_name, n, mean_v, rms_v, noisy in zip(
        to_lists(arrays["source"]), to_lists(arrays["channel"]), to_lists(arrays["range"]),
        to_lists(arrays["n"]), to_lists(arrays["mean"]), to_lists(arrays["rms"]), to_lists(arrays["noisy"]),
    ):
        rows.append(
            {
                "module": str(source), "channel": int(channel), "range": str(range_name),
                "n": int(n), "mean": float(mean_v), "rms": float(rms_v), "noisy": bool(noisy),
                "histogram": {"bins": [], "counts": []},
            }
        )
    return rows


def run(files: list[str], params: dict | None = None) -> dict:
    params = params or {}
    values_by_key: dict[tuple[str, int, str], list[float]] = {}
    passthrough: list[dict] = []

    for path in files:
        with uproot.open(path) as root_file:
            for name in tree_paths(root_file):
                tree = root_file[name]
                if name.endswith("pedestal_stats"):
                    passthrough.extend(_read_pedestal_stats(tree))
                    continue
                if not name.endswith("events"):
                    continue
                branches = branch_names(tree)
                prefixes = sorted(
                    b[: -len("_channel")] for b in branches
                    if b.endswith("_channel") and b[: -len("_channel")] + "_adc" in branches
                )
                for prefix in prefixes:
                    wanted = [f"{prefix}_channel", f"{prefix}_adc"]
                    has_range = f"{prefix}_high_range" in branches
                    if has_range:
                        wanted.append(f"{prefix}_high_range")
                    arrays = tree.arrays(wanted)
                    channels = to_lists(arrays[f"{prefix}_channel"])
                    adcs = to_lists(arrays[f"{prefix}_adc"])
                    ranges = to_lists(arrays[f"{prefix}_high_range"]) if has_range else None
                    for idx, (ch_row, adc_row) in enumerate(zip(channels, adcs)):
                        range_row = ranges[idx] if ranges is not None else [True] * len(ch_row)
                        for channel, adc, high in zip(ch_row, adc_row, range_row):
                            range_name = "high" if high else "low"
                            values_by_key.setdefault((prefix, int(channel), range_name), []).append(float(adc))

    channels = passthrough + _summarise(values_by_key, params)
    return {
        "script": "qdc_pedestal_summary",
        "files": [str(f) for f in files],
        "channels": channels,
        "n_noisy": sum(1 for c in channels if c["noisy"]),
    }
