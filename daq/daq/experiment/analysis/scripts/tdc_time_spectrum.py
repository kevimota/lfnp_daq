"""tdc_time_spectrum: histogram V1190/V1290 time_ps branches (§12.2)."""

from __future__ import annotations

import uproot

from .common import branch_names, fmean, histogram, to_lists, tree_paths


def run(files: list[str], params: dict | None = None) -> dict:
    params = params or {}
    bins = int(params.get("bins", 100))
    vrange = params.get("range") or params.get("vrange")
    if vrange is not None:
        vrange = (float(vrange[0]), float(vrange[1]))

    values_by_module: dict[str, list[float]] = {}
    for path in files:
        with uproot.open(path) as root_file:
            for name in tree_paths(root_file):
                if not name.endswith("events"):
                    continue
                tree = root_file[name]
                for branch in branch_names(tree):
                    if not branch.endswith("_time_ps"):
                        continue
                    module = branch[: -len("_time_ps")]
                    for row in to_lists(tree[branch].array()):
                        values_by_module.setdefault(module, []).extend(float(v) for v in row)

    modules = []
    for module, values in sorted(values_by_module.items()):
        hist = histogram(values, bins=bins, vrange=vrange)
        modules.append(
            {
                "module": module,
                "n": len(values),
                "mean": fmean(values),
                "min": float(min(values)) if values else None,
                "max": float(max(values)) if values else None,
                "bins": hist["bins"],
                "counts": hist["counts"],
            }
        )
    return {
        "script": "tdc_time_spectrum",
        "files": [str(f) for f in files],
        "modules": modules,
    }
