# Scans page

Route: `/scans`. Requires a login.

The table is paginated (20 runs per page) and can be searched by label. Each row
shows ID, label, status, creation time, and start time. Click a row to open the
run.

| Status | Meaning |
|---|---|
| `created` | Configured but never started. |
| `running` | The DAQ is running the scan. |
| `finished` | All selected points completed. |
| `stopped` | Stopped by the user. |
| `failed` | The scan failed; open the run and check the log. |

Row actions:

- **Play** (`created`) — start the run.
- **Stop** (`running`) — stop the run.
- **Redo** (`finished`, `stopped`, `failed`) — start it again from the beginning.
- **Delete** — remove the run and its data directory. This cannot be undone.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/scans-list.png</code><br>
  Scans table with a few runs and the New Scan button visible.
</div>

## Creating a scan

Click **New Scan**. The modal has a **Form / JSON** toggle. You can also load the
configuration of an existing run from the **Load config from existing run**
dropdown, which is the quickest way to repeat a scan.

Common fields:

| Field | Meaning |
|---|---|
| **Label** | Human-readable name shown in lists. |
| **Comments** | Free-text notes. |
| **Scan Type** | `HV Scan` (power-supply current/voltage scan) or `Digitizer Scan` (waveform acquisition, optionally combined with HV). |
| **Wait Time (s)** | Time to wait after the HV ramp settles before recording. |
| **Sample Interval (s)** | Seconds between power-supply samples. |
| **Samples per Point** | Number of power samples per voltage point (HV scan). |
| **End Voltage (V)** | HV value applied during cleanup. If below 100 V, channels are set to 15 V and then powered off; otherwise they are set to this voltage. |
| **Power Supply** | Which registered power supply to use. Required when any point has HV channels. |

### HV scan

An HV scan requires **at least one HV channel in every point**. Each point is a
list of `slot`, `channel`, and `voltage` rows:

```text
Point 1: slot 0, channel 0 → 100 V
Point 2: slot 0, channel 0 → 200 V
Point 3: slot 0, channel 0 → 300 V
```

Use **+ Add Point**, **+ Add Channel**, and **Remove** to build the sequence.
The scan ramps to each point, waits, records `Samples per Point` readings, then
moves to the next point.

### Digitizer scan

A digitizer scan acquires waveforms from a registered digitizer. It can also
apply HV if the points contain HV channels; if no point contains an HV channel,
the power supply is left untouched and only waveforms are recorded.

Digitizer fields:

| Field | Meaning |
|---|---|
| **Digitizer** | Registered digitizer to use. |
| **Trigger Mode** | See the table below. |
| **Number of Triggers** | Waveforms to acquire per point. Must be greater than 0. |
| **Record Length** | Samples per waveform. DT5742 is fixed at 1024; DT5743 is configurable. |
| **Sampling Frequency** | Board-specific options. |
| **Post Trigger Size (%)** | Fraction of the record kept after the trigger (0–100). |
| **DC Offset (mV)** | Input offset. 0 mV corresponds to DAC code `0x8000`. |
| **Channels** | Enable or disable individual channels. |

Trigger modes:

| Mode | DT5742 | DT5743 | Notes |
|---|---|---|---|
| `random` | Yes | Yes | Internal software trigger at **Trigger Frequency (Hz)**. |
| `external` | Yes | Yes | External trigger input (NIM). |
| `fast` | Yes | No | TR0 fast trigger. |
| `random-external` | Yes | Yes | Both sources; only physical (external) events count toward the goal. |
| `random-fast` | Yes | No | Both sources; only physical (TR0) events count toward the goal. |

In the two-trigger modes, random events are still recorded and shown separately,
but they do not advance the trigger goal. The live panel shows physical, random,
and total counts.

**TR0 (fast trigger) settings** (DT5742 only): you can digitize TR0, choose the
trigger edge, set the threshold and DC offset in mV (the DAC code is shown next
to the input), or apply a preset from the DT5742 manual: ECL, NIM, negative
0…−400 mV, negative 0…−200 mV, bipolar, TTL/positive ≥ 2 V, positive 0…2 V.

Supported boards: **DT5742** (board model 18) and **DT5743** (board model 27).
The hardware form lists other models, but the backend currently validates only
these two. Register the device first on [Hardware](hardware.md).

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/scan-new-hv.png</code><br>
  New Scan modal with the HV Scan type and two voltage points.
</div>

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/scan-new-digitizer.png</code><br>
  New Scan modal with the Digitizer Scan type and the TR0 settings visible.
</div>

Once a run exists, see [Scan detail](scan-detail.md) for monitoring and
downloads.
