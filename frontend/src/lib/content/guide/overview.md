# Overview page

Route: `/`. Public.

The Overview refreshes running scans every 5 seconds and system/sensor data every
30 seconds.

- **Sensor Data** — up to six charts configured in **Settings** (admin). Each
  chart shows one attribute of one sensor. If nothing is configured, the card
  explains how to set it up. See [Administration](administration.md).
- **Last Scan overview** — currently a placeholder card in the UI.
- **On-going Scans** — runs with status `running`, with their FSM state and
  current HV point. Click a run to open it.
- **Power Supplies** — registered power supplies and the channels used by
  running scans.
- **Recent Runs** — the five most recent non-running runs.
- **System** — DAQ reachability and disk usage of `/data/daq`.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/overview.png</code><br>
  Overview page with a running scan and at least one sensor chart.
</div>
