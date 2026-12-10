# LFNP DAQ — User Guide

This guide explains how to use the LFNP data acquisition system: logging in,
registering hardware, creating and running scans, reading live data, downloading
results, and managing sensors and users.

## Guide contents

- [Overview](overview.md) — the dashboard.
- [Scans](scans.md) — the run list and the New Scan form.
- [Scan detail](scan-detail.md) — monitor, log, edit, and download a run.
- [Hardware](hardware.md) — register power supplies and digitizers.
- [Detectors](detectors.md) — group HV/LV channels and switch between Standby and Working.
- [VME modules](vme.md) — drivers for the V1718 bridge, V965 QDC, and V1190/V1290 TDCs.
- [Sensors](sensors.md) — browse sensor history and send ESP32 data.
- [Administration](administration.md) — settings, users, and your profile.
- [Reference](reference.md) — result files and troubleshooting.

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

1. Open the frontend in your browser:
   - development stack: port `DEV_PORT` (default `5173`);
   - production stack: port `PROD_PORT` (default `3000`), or the address your
     reverse proxy serves.
2. Click **Login** in the top-right corner.
3. Enter your username and password.

`PUBLIC_API_URL` and `PUBLIC_API_PORT` configure the backend API address the
frontend calls; they do not change the page URL.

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
| **Detectors** | `/detectors` | Group HV/LV channels and switch them between Standby and Working. |
| **Sensors** | `/sensors` | Browse sensor history and charts. |
| **Help** | `/help` | This guide. |

**Settings**, **Admin**, and **Profile** are in the avatar menu.

## Typical workflows

### First setup

1. Copy `.env_reference` to `.env` and set `SECRET_KEY`, database credentials,
   `DAQ_API_KEY`, `SENSOR_API_KEY`, and the `FIRST_SUPERUSER` values.
2. Start the stack with `docker compose --profile dev up -d`.
3. Log in as the first superuser and change the password.
4. Register the power supply and digitizer on [Hardware](hardware.md).
5. Create a scan on [Scans](scans.md) and start it.

### Register users

1. Log in as an **admin** and open **Admin** from the avatar menu.
2. Click **Add User** and enter the username, email, and full name.
3. Leave **Admin** off for normal operators; enable it only for other admins.
4. Keep **Active** on so the account can log in.
5. Copy the temporary password from the dialog and give it to the user.
6. Ask the user to log in and change it in **Profile → Change Password**.

See [Administration → Registering users](administration.md#registering-users)
for the field rules and account management.

### Run an HV scan

1. [Hardware](hardware.md) → confirm the power supply exists.
2. [Scans](scans.md) → **New Scan** → **HV Scan**.
3. Choose the power supply, wait time, sample interval, samples per point, and
   end voltage.
4. Add one point per voltage step, each with at least one HV channel.
5. **Create Scan**, then press **Play**.
6. Open the run and watch **Monitor** / **Log** on [Scan detail](scan-detail.md).
7. When finished, use **Download** to get the CSVs and configuration.

### Run a digitizer scan

1. [Hardware](hardware.md) → register the digitizer and press **Test**.
2. [Scans](scans.md) → **New Scan** → **Digitizer Scan**.
3. Choose the digitizer, trigger mode, number of triggers, sampling frequency,
   record length, post-trigger size, and channels.
4. For TR0 modes, set the threshold/offset or apply a preset.
5. Add HV points if the scan should also ramp voltages; otherwise leave the
   points empty.
6. **Create Scan**, then **Play**. Waveforms appear under **Live Data**.

### Resume or redo part of a scan

Open the run → **Manage points** on [Scan detail](scan-detail.md):

- **Resume from point N** continues at the first incomplete point.
- **Redo selected (N)** re-runs only the checked points.

A paused scan resumes by redoing the current point; the partial recording is
discarded.
