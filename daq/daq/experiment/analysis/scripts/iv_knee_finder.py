"""iv_knee_finder: fit the I-V knee per HV channel from ROOT files (§12.2)."""

from __future__ import annotations

import uproot

from ...calibration import find_iv_knee
from .common import fmean, to_lists, tree_paths


def _fit_channel(key: dict, by_voltage: dict[float, list[tuple[float, float]]]) -> dict:
    voltages = sorted(by_voltage)
    v_mon = [fmean([v for v, _i in by_voltage[v]]) for v in voltages]
    i_mon = [fmean([i for _v, i in by_voltage[v]]) for v in voltages]
    knee = find_iv_knee(v_mon, i_mon)
    return {
        **key,
        "knee_voltage": knee.get("knee_voltage"),
        "knee_status": knee.get("status"),
        "sse": knee.get("sse"),
        "reduced_chi2": knee.get("reduced_chi2"),
        "left_slope": knee.get("left_slope"),
        "right_slope": knee.get("right_slope"),
        "n_points": len(voltages),
        "iv_points": [
            {"v_commanded": float(v), "v_mon": float(vm), "i_mon": float(im)}
            for v, vm, im in zip(voltages, v_mon, i_mon)
        ],
    }


def _read_iv_scan(tree) -> dict[tuple, dict[float, list[tuple[float, float]]]]:
    arrays = tree.arrays(["channel_id", "ps_id", "slot", "channel", "v_mon", "i_mon", "v_commanded"])
    grouped: dict[tuple, dict[float, list[tuple[float, float]]]] = {}
    keys: dict[tuple, dict] = {}
    rows = zip(
        to_lists(arrays["channel_id"]), to_lists(arrays["ps_id"]), to_lists(arrays["slot"]),
        to_lists(arrays["channel"]), to_lists(arrays["v_mon"]), to_lists(arrays["i_mon"]),
        to_lists(arrays["v_commanded"]),
    )
    for channel_id, ps_id, slot, channel, v_mon, i_mon, v_cmd in rows:
        gkey = (int(channel_id), int(ps_id), int(slot), int(channel))
        keys[gkey] = {
            "channel_id": int(channel_id), "ps_id": int(ps_id), "slot": int(slot), "channel": int(channel),
        }
        grouped.setdefault(gkey, {}).setdefault(float(v_cmd), []).append((float(v_mon), float(i_mon)))
    return {gkey: grouped[gkey] for gkey in keys}, keys


def _read_hv_monitoring(tree):
    arrays = tree.arrays(["hv_vmon", "hv_imon"])
    vmon_rows = to_lists(arrays["hv_vmon"])
    imon_rows = to_lists(arrays["hv_imon"])
    grouped: dict[tuple, dict[float, list[tuple[float, float]]]] = {}
    keys: dict[tuple, dict] = {}
    for v_row, i_row in zip(vmon_rows, imon_rows):
        for idx, (v_mon, i_mon) in enumerate(zip(v_row, i_row)):
            gkey = (0, 0, 0, idx)
            keys[gkey] = {"channel_id": 0, "ps_id": 0, "slot": 0, "channel": idx}
            grouped.setdefault(gkey, {}).setdefault(float(v_mon), []).append((float(v_mon), float(i_mon)))
    return grouped, keys


def run(files: list[str], params: dict | None = None) -> dict:
    params = params or {}
    channels: list[dict] = []
    for path in files:
        with uproot.open(path) as root_file:
            names = tree_paths(root_file)
            if "iv_scan" in names:
                grouped, keys = _read_iv_scan(root_file["iv_scan"])
            else:
                monitoring = [n for n in names if n.endswith("hv_monitoring")]
                if not monitoring:
                    raise ValueError(f"No iv_scan or hv_monitoring tree in {path}")
                grouped, keys = {}, {}
                for name in monitoring:
                    g, k = _read_hv_monitoring(root_file[name])
                    for gkey, by_v in g.items():
                        keys.setdefault(gkey, k[gkey])
                        target = grouped.setdefault(gkey, {})
                        for voltage, samples in by_v.items():
                            target.setdefault(voltage, []).extend(samples)
            for gkey, by_voltage in grouped.items():
                channels.append(_fit_channel(keys[gkey], by_voltage))

    knees = {
        str(c["channel_id"] or c["channel"]): c["knee_voltage"]
        for c in channels if c["knee_status"] == "ok"
    }
    return {
        "script": "iv_knee_finder",
        "files": [str(f) for f in files],
        "channels": channels,
        "knees": knees,
    }
