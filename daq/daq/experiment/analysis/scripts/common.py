"""Shared helpers for analysis scripts: tree discovery and plain-JSON values."""

from __future__ import annotations

from statistics import mean, pstdev
from typing import Any


def tree_paths(root_file) -> list[str]:
    """All TTree paths (e.g. ``point_000/events``) in an open uproot file."""
    names = []
    for key in root_file.keys(recursive=True):
        obj = root_file[key]
        if getattr(obj, "classname", "") in ("TTree", "ROOT::RNTuple"):
            if obj.classname == "TTree":
                names.append(key.rstrip(";1"))
    return sorted(names)


def branch_names(tree) -> list[str]:
    names = list(tree.keys())
    # uproot exposes variable-length offset branches as "n<branch>".
    return [b for b in names if not (b.startswith("n") and b[1:] in names)]


def to_lists(array) -> list:
    """Akward/numpy array -> plain python lists."""
    if hasattr(array, "to_list"):
        return array.to_list()
    return list(array)


def fmean(values) -> float:
    return float(mean(values)) if values else float("nan")


def frms(values) -> float:
    """Population RMS (standard deviation) of a sample list."""
    return float(pstdev(values)) if len(values) > 1 else 0.0


def histogram(values, bins: int = 50, vrange: Any = None) -> dict:
    import numpy as np

    arr = np.asarray([float(v) for v in values if v is not None], dtype=float)
    if arr.size == 0:
        return {"bins": [], "counts": []}
    counts, edges = np.histogram(arr, bins=int(bins), range=vrange)
    return {
        "bins": [float(x) for x in edges],
        "counts": [int(x) for x in counts],
    }
