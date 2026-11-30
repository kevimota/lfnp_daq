# Scan detail page

Route: `/scans/<id>`. Requires a login.

The header shows the run ID and label. The page has four tabs.

## Monitor

- **DB** — the run status stored in PostgreSQL.
- **FSM** — the live DAQ state (`configuring`, `waiting`, `recording`, `paused`,
  `finished`, `failed`, `halted`).
- **Point** — current point / total points.
- **WebSocket** — whether live data is connected.

Controls:

| Button | When it works | Effect |
|---|---|---|
| **Start** | The run is halted/finished/failed and the configuration is valid. | Starts the scan. |
| **Stop** | The scan is configuring, waiting, recording, or paused. | Stops the scan and marks it stopped. |
| **Pause** | The scan is configuring, waiting, or recording. | Pauses; the current point's partial recording is discarded. |
| **Resume** | The scan is paused. | Redoes the current point from the beginning. |
| **Delete** | Always. | Deletes the run and its data. |

**Scan Progress** shows completed/total points, the active point, and a
**Manage points** modal. The modal lists every point with status, voltages, and
sample/trigger counts. From there you can:

- **Resume from point N** — start at the first incomplete point.
- **Redo selected (N)** — re-run only the checked points.

**Live Data** shows the latest power-supply readings and, for digitizer scans,
the latest waveforms. Use the header to collapse it.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/scan-detail-monitor.png</code><br>
  Monitor tab during a running scan, with the progress bar and live data open.
</div>

## Log

Shows `daq.log` for the run: FSM transitions, point configuration, recording
start, HV warnings/retries, and the final result. Use it first when a run fails.

## Edit

- **Run Details** — change the label and comments.
- **Configuration** — edit the scan settings in a form or as raw JSON, then
  **Save Configuration**. The same validation as the New Scan form applies.
- **Voltage Points** — add/remove points and channels.

Changing a configuration does not affect a run that is already active.

## Download

Lists every file in the run directory with its size. Download individual files
or the whole run as a ZIP. The ZIP is cached on the DAQ and rebuilt automatically
when the run data changes.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/scan-detail-download.png</code><br>
  Download tab with a few result files and the Download All button.
</div>

See [Reference](reference.md) for the files each run contains. To create another
run, go back to [Scans](scans.md).
