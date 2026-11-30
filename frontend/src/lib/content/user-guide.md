# LFNP DAQ — User Guide

This guide explains how to use the LFNP data acquisition system: logging in,
registering hardware, creating and running scans, reading live data, downloading
results, and managing sensors and users.

> **Screenshots:** the dashed boxes below are placeholders. To fill one, put the
> image in `frontend/static/help-assets/` and replace the box with
> `![Description](help-assets/name.png)`. The same relative path works in the app
> and on the GitHub Pages site.

## What the system does

The system controls CAEN high-voltage power supplies and CAEN digitizers, runs
automated scans, streams live readings to the browser, and stores the results on
disk.

| Service | What it does |
|---|---|
| **Frontend** | The web interface you use in the browser. |
| **Backend** | Authentication, users, scan configuration, and the REST API. |
| **DAQ** | Talks to the CAEN hardware, runs the scan, and writes the data files. |
| **PostgreSQL** | Stores users, hardware definitions, scan configurations, runs, sensor data, and settings. |

Data is written under `/data/daq/raw/run_<id>/`. The backend and the DAQ share
that volume.

## Roles

| Role | Can do |
|---|---|
| **Anonymous** | View the Overview, Sensors, and Help. Data that needs a login is hidden and a warning is shown. |
| **User** | Everything above, plus create/edit/delete scans, start/stop/pause/resume runs, download data, manage hardware, and edit their own profile. |
| **Admin** | Everything a user can do, plus manage users, reset passwords, and configure the Overview charts. |

The first admin is created from `FIRST_SUPERUSER`, `FIRST_SUPERUSER_PASSWORD`,
and `FIRST_SUPERUSER_EMAIL` in `.env` the first time the backend starts.

## Logging in

1. Open the frontend (development: `http://localhost:5173`).
2. Click **Login** in the top-right corner.
3. Enter your username and password.

After logging in, the avatar menu gives you **Profile**, **Settings** (admin
only), **Admin** (admin only), and **Logout**.

Change the initial admin password from **Profile → Change Password** as soon as
possible.

## The sidebar

| Item | Route | Purpose |
|---|---|---|
| **Overview** | `/` | Dashboard: sensor charts, running scans, power supplies, recent runs, system health, disk usage. |
| **Scans** | `/scans` | List of all runs and the **New Scan** form. |
| **Hardware** | `/hardware` | Register CAEN power supplies and digitizers. |
| **Sensors** | `/sensors` | Browse sensor history and charts. |
| **Help** | `/help` | This guide. |

**Settings**, **Admin**, and **Profile** are in the avatar menu.

## Overview page

Route: `/`. Public.

The Overview refreshes running scans every 5 seconds and system/sensor data every
30 seconds.

- **Sensor Data** — up to six charts configured in **Settings** (admin). Each
  chart shows one attribute of one sensor. If nothing is configured, the card
  explains how to set it up.
- **Last Scan overview** — currently a placeholder card in the UI.
- **On-going Scans** — runs with status `running`, with their FSM state and
  current HV point. Click a run to open it.
- **Power Supplies** — registered power supplies and the channels used by
  running scans.
- **Recent Runs** — the five most recent non-running runs.
- **System** — DAQ reachability and disk usage of `/data/daq`.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/overview.png</code><br>
  Overview page with a running scan and at least one sensor chart.
</div>

## Scans page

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
  <code>help-assets/scans-list.png</code><br>
  Scans table with a few runs and the New Scan button visible.
</div>

### Creating a scan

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

#### HV scan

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

#### Digitizer scan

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
these two.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/scan-new-hv.png</code><br>
  New Scan modal with the HV Scan type and two voltage points.
</div>

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/scan-new-digitizer.png</code><br>
  New Scan modal with the Digitizer Scan type and the TR0 settings visible.
</div>

## Scan detail page

Route: `/scans/<id>`. Requires a login.

The header shows the run ID and label. The page has four tabs.

### Monitor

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
  <code>help-assets/scan-detail-monitor.png</code><br>
  Monitor tab during a running scan, with the progress bar and live data open.
</div>

### Log

Shows `daq.log` for the run: FSM transitions, point configuration, recording
start, HV warnings/retries, and the final result. Use it first when a run fails.

### Edit

- **Run Details** — change the label and comments.
- **Configuration** — edit the scan settings in a form or as raw JSON, then
  **Save Configuration**. The same validation as the New Scan form applies.
- **Voltage Points** — add/remove points and channels.

Changing a configuration does not affect a run that is already active.

### Download

Lists every file in the run directory with its size. Download individual files
or the whole run as a ZIP. The ZIP is cached on the DAQ and rebuilt automatically
when the run data changes.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/scan-detail-download.png</code><br>
  Download tab with a few result files and the Download All button.
</div>

## Hardware page

Route: `/hardware`. Requires a login.

### CAEN power supplies

The table shows the registered power supplies: name, system type, link type,
argument, and username. Passwords are never returned by the API.

- **New Power Supply / Edit** — name, system type (SY1527, SY2527, SY4527,
  SY5527, N568, V65XX, …), link type (TCPIP, RS232, CAENET, USB, OPTLINK,
  USB_VCP, USB3, A4818), argument (IP address or connection string), username,
  and password.
- **Delete** — removes the power supply and unlinks it from scan configurations.
  Existing configurations keep their other settings.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/hardware-power.png</code><br>
  Hardware page showing the power-supply table.
</div>

### CAEN digitizers

The table shows name, board model, connection type, argument, conet node, VME
base address, and comment.

- **New Digitizer / Edit** — name, board model (DT5742, DT5743, and the
  N6742/N6743/V1742/V1743 variants), connection type (USB, OPTICAL_LINK,
  USB_A4818, ETH_V4718, USB_V4718), argument, conet node, VME base address, and
  a comment.
- **Test** — opens the device and reports the model, serial number, and link
  used, or an error hint.
- **Scan Connected Digitizers** — enumerates devices on links 0–9 and lets you
  copy a detected link into a new digitizer.
- **Delete** — removes the digitizer and unlinks it from configurations.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/hardware-digitizer.png</code><br>
  Hardware page showing the digitizer table and the Test button.
</div>

## Sensors page

Route: `/sensors`. Public.

Sensors are small devices (for example ESP32 boards) that POST JSON readings to
the backend. The page lets you browse their history:

1. Select a sensor.
2. Choose which attributes to plot.
3. Optionally set a **From** / **To** time range. Without a range, the latest
   100 readings are shown.
4. Click **Refresh**.

Each attribute gets its own chart. The time range cannot be in the future, and
**To** must be later than **From**.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/sensors.png</code><br>
  Sensors page with a sensor selected and two attribute charts.
</div>

### Sending sensor data (ESP32)

`POST /sensor` with the shared key in the `X-API-Key` header:

```bash
curl -X POST http://localhost:8000/sensor \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $SENSOR_API_KEY" \
  -d '{"name":"lab-esp32-1","data":{"temperature":23.4,"humidity":41.2}}'
```

Rules:

- `name` is at most 64 characters.
- `data` is a JSON object; each key becomes an attribute you can chart.
- The request body is limited to 1 MB.
- The key must match `SENSOR_API_KEY` in `.env`.

Reading data:

```bash
# Latest 100 readings for one sensor
curl "http://localhost:8000/sensor?name=lab-esp32-1&limit=100"

# Names and attributes currently known
curl http://localhost:8000/sensor/names

# Time range (ISO 8601)
curl "http://localhost:8000/sensor?name=lab-esp32-1&from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"
```

The read endpoints are public; posting requires the API key.

## Settings page (admin)

Route: `/settings`. Admin only.

Configure up to **six** charts for the Overview page. For each row choose a
sensor, one of its attributes, and an optional unit (for example `°C`). Save to
apply. The configuration is stored in the `app_settings` table under the key
`overview_sensors`.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/settings.png</code><br>
  Settings page with two Overview chart rows.
</div>

## Admin page (admin)

Route: `/admin`. Admin only.

The user table shows username, full name, email, admin flag, and active flag.

- **Add User** — creates a user with a generated temporary password. The
  password is shown once; copy it and give it to the user.
- **Edit** — change username, full name, email, admin, and active flags.
- **Reset password** — generates a new temporary password, shown once.
- **Delete** — removes the user. You cannot delete your own account.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/admin.png</code><br>
  Admin page with a few users and the Add User button.
</div>

## Profile page

Route: `/profile`. Requires a login.

- **Account Information** — change username, full name, and email.
- **Change Password** — current password, new password, confirmation. Passwords
  must be at least 8 characters.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>help-assets/profile.png</code><br>
  Profile page with the account form and change-password card.
</div>

## Typical workflows

### First setup

1. Copy `.env_reference` to `.env` and set `SECRET_KEY`, database credentials,
   `DAQ_API_KEY`, `SENSOR_API_KEY`, and the `FIRST_SUPERUSER` values.
2. Start the stack with `docker compose --profile dev up -d`.
3. Log in as the first superuser and change the password.
4. Register the power supply and digitizer on **Hardware**.
5. Create a scan on **Scans** and start it.

### Run an HV scan

1. **Hardware** → confirm the power supply exists.
2. **Scans** → **New Scan** → **HV Scan**.
3. Choose the power supply, wait time, sample interval, samples per point, and
   end voltage.
4. Add one point per voltage step, each with at least one HV channel.
5. **Create Scan**, then press **Play**.
6. Open the run and watch **Monitor** / **Log**.
7. When finished, use **Download** to get the CSVs and configuration.

### Run a digitizer scan

1. **Hardware** → register the digitizer and press **Test**.
2. **Scans** → **New Scan** → **Digitizer Scan**.
3. Choose the digitizer, trigger mode, number of triggers, sampling frequency,
   record length, post-trigger size, and channels.
4. For TR0 modes, set the threshold/offset or apply a preset.
5. Add HV points if the scan should also ramp voltages; otherwise leave the
   points empty.
6. **Create Scan**, then **Play**. Waveforms appear under **Live Data**.

### Resume or redo part of a scan

Open the run → **Manage points**:

- **Resume from point N** continues at the first incomplete point.
- **Redo selected (N)** re-runs only the checked points.

A paused scan resumes by redoing the current point; the partial recording is
discarded.

## Result files

Each run lives in `/data/daq/raw/run_<id>/`:

| File | Contents |
|---|---|
| `power_data_point_<i>.csv` | One row per power sample: `timestamp`, `slot`, `channel`, `voltage`, `current`, `is_on`, `overcurrent`, `overvoltage`. |
| `digitizer_point_<i>.root` | Waveforms and metadata for a digitizer point. |
| `configuration.json` | The scan configuration used for the run. |
| `progress.json` | Per-point status, voltages, sample/trigger counts, timestamps. |
| `daq.log` | Timestamped FSM events, warnings, and failures. |

The ZIP download is cached at `/data/daq/cache/run_<id>.zip` and rebuilt when the
run directory changes.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| A warning says values are hidden until login | The endpoint needs a JWT. Log in. |
| `401` / `403` | Missing, expired, or insufficient credentials. Log in again; admin pages need an admin account. |
| **DAQ Service: Unreachable** | The `daq` container is down or the CAEN libraries failed to load. Check `docker compose logs daq-dev`. |
| `Channels already in use by another active run` | Two runs use the same power supply and overlapping slot/channel. Stop one or change the points. |
| `Digitizer already in use by another active run` | Stop the other run using that digitizer. |
| `HV scan point N has no HV channel` | Every HV point needs at least one channel. |
| `trigger_mode ... not allowed` | The mode is not supported by the selected board model. |
| `number_of_triggers must be > 0` | Set a positive trigger count for digitizer scans. |
| `trigger_frequency_hz must be > 0` | Random trigger modes need a positive frequency. |
| CAEN HV warnings in the log | Transient mainframe errors are retried every 10 seconds. If they persist, check the link, address, and credentials. |
| Download returns `401` | Downloads use a token in the query string; open them from the app rather than copying the URL after logout. |
| Disk usage near 100% | Delete old runs or increase the `daq-data` volume. |

For deeper API details and hardware setup, see the module documentation:
[backend](https://github.com/kevimota/lfnp_daq/blob/main/backend/README.md),
[DAQ](https://github.com/kevimota/lfnp_daq/blob/main/daq/README.md), and
[frontend](https://github.com/kevimota/lfnp_daq/blob/main/frontend/README.md).
