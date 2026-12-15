"""Registry of built-in analysis scripts (§12.1 — version-controlled only)."""

from __future__ import annotations

from typing import Callable

from .scripts import iv_knee_finder, qdc_pedestal_summary, run_stability_summary, tdc_time_spectrum

ScriptFn = Callable[[list[str], dict | None], dict]

SCRIPTS: dict[str, tuple[ScriptFn, str]] = {
    "iv_knee_finder": (
        iv_knee_finder.run,
        "Fit the I-V knee voltage per HV channel from iv_scan/hv_monitoring trees.",
    ),
    "qdc_pedestal_summary": (
        qdc_pedestal_summary.run,
        "Per-channel V965 pedestal mean/RMS summary with noisy-channel flags.",
    ),
    "tdc_time_spectrum": (
        tdc_time_spectrum.run,
        "Histogram of V1190/V1290 time_ps branches per module.",
    ),
    "run_stability_summary": (
        run_stability_summary.run,
        "Downsampled VMon/IMon/VCorr/env series and trigger rate across stable-run chunks.",
    ),
}


def get_script(name: str) -> ScriptFn:
    try:
        return SCRIPTS[name][0]
    except KeyError:
        raise ValueError(f"Unknown analysis script: {name!r}") from None


def script_names() -> list[dict]:
    return [{"name": name, "description": desc} for name, (_fn, desc) in sorted(SCRIPTS.items())]
