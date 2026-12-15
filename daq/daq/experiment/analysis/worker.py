"""Isolated analysis worker: reads one JSON job on stdin, prints result JSON.

Run as ``python -m daq.experiment.analysis.worker`` by the runner subprocess.
Never import this in the DAQ process.
"""

from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        from .registry import get_script

        result = get_script(payload["script"])(list(payload.get("files") or []), payload.get("params") or {})
        sys.stdout.write(json.dumps(result))
        sys.stdout.flush()
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
