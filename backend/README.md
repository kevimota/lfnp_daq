# Backend

FastAPI REST API for the LFNP DAQ system. It handles authentication, users,
power-supply and digitizer definitions, scan configuration and run records, and
proxies scan control and downloads to the DAQ engine. It also receives sensor
data and stores application settings.

- Framework: FastAPI + SQLModel
- Database: PostgreSQL
- Auth: OAuth2 password flow, JWT bearer tokens
- Internal auth to the DAQ: `X-DAQ-Key` header

Base URL in development: `http://localhost:8000`.

## Authentication

Login with a form-encoded request; the response contains a bearer token:

```bash
curl -X POST http://localhost:8000/login/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=admin&password=your-password"
```

```json
{ "access_token": "eyJ...", "token_type": "bearer" }
```

Send it on protected endpoints:

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/login/token \
  -d "username=admin&password=your-password" | jq -r .access_token)

curl http://localhost:8000/users/me -H "Authorization: Bearer $TOKEN"
```

Tokens expire after `ACCESS_TOKEN_EXPIRE_MINUTES`. File and ZIP downloads also
accept the token as a query parameter (`?token=...`) because a browser download
cannot set an `Authorization` header. The WebSocket proxy uses the same scheme.

## Endpoints

### Authentication and users

| Method | Path | Access | Description |
|---|---|---|---|
| POST | `/login/token` | Public | OAuth2 login, returns a JWT. |
| GET | `/users/me` | User | Current profile. |
| PATCH | `/users/me` | User | Update own username, full name, email. |
| PATCH | `/users/me/password` | User | Change own password. |
| GET | `/users` | Admin | List users (`skip`, `limit`). |
| POST | `/users` | Admin | Create a user; returns a generated temporary password once. |
| GET | `/users/{id}` | Admin | Get one user. |
| PATCH | `/users/{id}` | Admin | Update any user, including admin/active flags. |
| POST | `/users/{id}/reset-password` | Admin | Reset to a generated temporary password (returned once). |
| DELETE | `/users/{id}` | Admin | Delete a user. Admins cannot delete themselves. |

Create a user:

```bash
curl -X POST http://localhost:8000/users \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"username":"operator","email":"operator@example.com","full_name":"Operator","is_superuser":false,"is_active":true}'
```

The response includes `temporary_password`. It is not stored in plain text and
is not returned again.

Change your password:

```bash
curl -X PATCH http://localhost:8000/users/me/password \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"current_password":"old","new_password":"at-least-8-chars"}'
```

### DAQ runs

All run endpoints except `/daq/health` require a logged-in user.

| Method | Path | Description |
|---|---|---|
| GET | `/daq/health` | Proxy to the DAQ health check. |
| GET | `/daq/runs` | Paginated list (`page`, `per_page` ≤ 100, `search` on label). |
| POST | `/daq/runs` | Create a configuration and a run. |
| GET | `/daq/runs/{id}` | Get one run. |
| PATCH | `/daq/runs/{id}` | Update `label` and `comments`. |
| DELETE | `/daq/runs/{id}` | Delete the run, its data directory, and the cached ZIP. |
| POST | `/daq/runs/{id}/start` | Start the scan. Optional body `{ "start_point": N }` or `{ "points": [..] }`. |
| POST | `/daq/runs/{id}/stop` | Stop the scan. |
| POST | `/daq/runs/{id}/pause` | Pause the scan. |
| POST | `/daq/runs/{id}/resume` | Resume the scan. |
| GET | `/daq/runs/{id}/status` | Live FSM status. |
| GET | `/daq/runs/{id}/progress` | Per-point progress manifest. |
| GET | `/daq/runs/{id}/info` | FSM info (run id, current point, HV point). |
| GET | `/daq/runs/{id}/log` | `daq.log` as plain text. |
| GET | `/daq/runs/{id}/files` | List result files and sizes. |
| GET | `/daq/runs/{id}/files/{filename}` | Download one file (`?token=`). |
| GET | `/daq/runs/{id}/download` | Download the run as a ZIP (`?token=`). |

Create an HV scan:

```bash
curl -X POST http://localhost:8000/daq/runs \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "type": "hv_scan",
    "label": "HV 100-300 V",
    "comments": "first pass",
    "wait_time_seconds": 30,
    "sample_interval_seconds": 1.0,
    "number_of_samples": 60,
    "end_voltage": 0,
    "power_supply": 1,
    "voltage_points": [
      [{"slot": 0, "channel": 0, "voltage": 100}],
      [{"slot": 0, "channel": 0, "voltage": 200}],
      [{"slot": 0, "channel": 0, "voltage": 300}]
    ]
  }'
```

Create a digitizer scan:

```bash
curl -X POST http://localhost:8000/daq/runs \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "type": "digitizer_scan",
    "label": "Waveforms",
    "wait_time_seconds": 10,
    "sample_interval_seconds": 1.0,
    "number_of_samples": 60,
    "end_voltage": 0,
    "digitizer_id": 1,
    "trigger_mode": "random",
    "trigger_frequency_hz": 1000,
    "sampling_frequency_hz": 5000000000,
    "number_of_triggers": 1000,
    "record_length": 1024,
    "post_trigger_size": 50,
    "dc_offset": 0,
    "channels": [{"channel": 0, "enabled": true}],
    "voltage_points": []
  }'
```

Start, watch, and download:

```bash
curl -X POST http://localhost:8000/daq/runs/12/start \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{}'

curl http://localhost:8000/daq/runs/12/status -H "Authorization: Bearer $TOKEN"
curl http://localhost:8000/daq/runs/12/progress -H "Authorization: Bearer $TOKEN"
curl -OJ "http://localhost:8000/daq/runs/12/download?token=$TOKEN"
```

Live data WebSocket: `ws://localhost:8000/daq/ws/{run_id}?token=<JWT>`.

#### Validation rules

| Scan type | Rule |
|---|---|
| `hv_scan` | At least one point, and every point has at least one channel. |
| `digitizer_scan` | `digitizer_id` required and must exist. |
| `digitizer_scan` | Board must be DT5742 (`18`) or DT5743 (`27`). |
| `digitizer_scan` | Trigger mode must be allowed for the board. |
| `digitizer_scan` | `number_of_triggers > 0`. |
| `digitizer_scan` | `random` mode requires `trigger_frequency_hz > 0`. |
| `digitizer_scan` | Sampling frequency must be one of the board's values. |
| `digitizer_scan` | `post_trigger_size` is a percentage 0–100. |
| `digitizer_scan` | TR0 threshold/offset are 16-bit DAC values (0–65535). |
| `digitizer_scan` | `fast_trigger_edge` is `rising` or `falling`. |
| `digitizer_scan` | Enabled channels must be inside the board's channel count. |
| any | `type` must be `hv_scan` or `digitizer_scan`. |

Trigger modes by board:

| Board | Allowed modes |
|---|---|
| DT5742 (18) | `random`, `external`, `fast`, `random-external`, `random-fast` |
| DT5743 (27) | `random`, `external`, `random-external` |

Sampling frequencies:

| Board | Values (Hz) |
|---|---|
| DT5742 (18) | 5e9, 2.5e9, 1e9, 750e6 |
| DT5743 (27) | 3.2e9, 1.6e9, 800e6, 400e6 |

The backend also rejects overlapping HV channels or a digitizer already used by
another running scan, and it reconciles runs stuck in `running` at startup when
the DAQ is reachable but no longer has them.

### Configurations

| Method | Path | Description |
|---|---|---|
| GET | `/daq/configs` | List all configurations. |
| GET | `/daq/configs/{id}` | Get one configuration. |
| PUT | `/daq/configs/{id}` | Replace a configuration (same validation as run creation). |
| DELETE | `/daq/configs/{id}` | Delete a configuration; `409` if runs reference it. |

### Hardware

All hardware endpoints require a logged-in user.

| Method | Path | Description |
|---|---|---|
| GET | `/hardware/caen-ps` | List power supplies (passwords are never returned). |
| POST | `/hardware/caen-ps` | Create a power supply. |
| GET | `/hardware/caen-ps/{id}` | Get one power supply. |
| PUT | `/hardware/caen-ps/{id}` | Update a power supply. |
| DELETE | `/hardware/caen-ps/{id}` | Delete it and unlink it from configurations. |
| GET | `/hardware/caen-digitizers` | List digitizers. |
| POST | `/hardware/caen-digitizers` | Create a digitizer. |
| GET | `/hardware/caen-digitizers/{id}` | Get one digitizer. |
| PUT | `/hardware/caen-digitizers/{id}` | Update a digitizer. |
| DELETE | `/hardware/caen-digitizers/{id}` | Delete it and unlink it from configurations. |
| POST | `/hardware/caen-digitizers/{id}/test` | Open the device through the DAQ and report model/serial. |
| POST | `/hardware/caen-digitizers/scan` | Enumerate devices on links 0–9. |

Power-supply body:

```json
{
  "name": "Mainframe",
  "system_type": 2,
  "link_type": 0,
  "arg": "192.0.2.10",
  "username": "user",
  "password": "secret"
}
```

Digitizer body:

```json
{
  "name": "DT5742",
  "board_model": 18,
  "connection_type": 0,
  "arg": "USB",
  "conet_node": 0,
  "vme_base_address": 0,
  "comment": "bench unit"
}
```

Enumerate connected digitizers:

```bash
curl -X POST http://localhost:8000/hardware/caen-digitizers/scan \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"connection_type":0,"conet_node":0,"vme_base_address":0}'
```

### Detectors

Detectors group power-supply channels and hold a standby and working setpoint
per channel. All endpoints require a logged-in user; any user may configure and
operate detectors.

| Method | Path | Description |
|---|---|---|
| GET | `/detectors` | List detectors with their channels. |
| POST | `/detectors` | Create a detector, optionally with channels. |
| GET | `/detectors/{id}` | Get one detector. |
| PUT | `/detectors/{id}` | Update name, description, notes. |
| DELETE | `/detectors/{id}` | Delete the detector and its channels. |
| POST | `/detectors/{id}/channels` | Attach a channel. |
| PUT | `/detectors/{id}/channels/{channel_id}` | Update a channel. |
| DELETE | `/detectors/{id}/channels/{channel_id}` | Detach a channel. |
| POST | `/detectors/{id}/apply` | Apply `{"state": "standby"}` or `{"state": "on"}`. |
| POST | `/detectors/{id}/off` | Ramp to zero and power off every channel. |
| GET | `/detectors/{id}/status` | Live per-channel values and derived detector state. |

Channel body:

```json
{
  "power_supply_id": 1,
  "slot": 0,
  "channel": 0,
  "kind": "hv",
  "label": "Drift",
  "standby_value": 0,
  "working_value": 300,
  "unit": "V",
  "iset_value": 0.5,
  "rup_value": 10,
  "rdwn_value": 10
}
```

`iset_value` (I0Set), `rup_value` (RUp) and `rdwn_value` (RDWn) are optional.
When set they are written to the hardware on every apply; when `null` the
hardware value is left untouched. Only the voltages are checked against SVMax.

A physical channel `(power_supply_id, slot, channel)` can belong to one detector
only. Setpoints are validated against the channel's voltage limit `SVMax` (read
from the DAQ) when saving and again right before applying. Saving configuration
never changes the hardware; only `apply` and `off` do. Deleting a power supply
leaves detector channels in place marked `is_orphaned`, so they show as unusable
until edited.

`GET /detectors/{id}/status` returns per channel `vset`, `vmon`, `iset`, `imon`,
`is_on`, `ramping`, `tripped`, `status_raw`, plus a detector `state`. Priority:
`error` (DAQ unreachable) > `trip` (hardware trip) > `ramping` > `off` > `on` >
`standby` > `undefined`. `on`/`standby` require the channel to be powered on and
within 10 % of the corresponding setpoint.

### Sensors

Sensor writes require the shared key; reads are public.

| Method | Path | Access | Description |
|---|---|---|---|
| POST | `/sensor` | `X-API-Key` | Store one reading. |
| GET | `/sensor` | Public | Query readings. |
| GET | `/sensor/names` | Public | Latest attributes for each sensor. |

```bash
curl -X POST http://localhost:8000/sensor \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $SENSOR_API_KEY" \
  -d '{"name":"lab-esp32-1","data":{"temperature":23.4,"humidity":41.2}}'
```

Query parameters for `GET /sensor`:

| Parameter | Description |
|---|---|
| `name` | Filter by sensor name. |
| `from` / `to` | ISO 8601 time range. Cannot be in the future; `to` must be after `from`. |
| `limit` | 1–10000. Default 100 without a range, 10000 with one. |
| `order` | `asc` or `desc` (default). |

`POST /sensor` accepts at most 1 MB, `name` is at most 64 characters, and `data`
must be a JSON object. A missing key returns `401`; a wrong key returns `403`.

### Settings

| Method | Path | Access | Description |
|---|---|---|---|
| GET | `/settings` | Public | All settings, or one with `?key=`. |
| PUT | `/settings/{key}` | Admin | Create or replace a setting. |

The frontend stores the Overview chart configuration under `overview_sensors`.

```bash
curl -X PUT http://localhost:8000/settings/overview_sensors \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '[{"sensor":"lab-esp32-1","attribute":"temperature","unit":"°C"}]'
```

### System

| Method | Path | Description |
|---|---|---|
| GET | `/system/health` | Backend status plus DAQ reachability. |
| GET | `/system/storage` | Disk usage of `/data/daq` (proxied to the DAQ). |

## Database

The backend owns the schema. Migrations live in `alembic/versions/` and are
applied automatically by `prestart.py` before the API starts (both the dev and
prod containers run it). The DAQ only reads and writes run status.

| Table | Contents |
|---|---|
| `user` | Accounts, hashed passwords, admin/active flags. |
| `caen_ps` | Power supplies: name, system type, link type, argument, credentials. |
| `caen_digitizer` | Digitizers: name, board model, connection type, argument, node, VME base, comment. |
| `detector` | Detector name, description, notes, timestamps. |
| `detector_channel` | Detector FK, physical power supply/slot/channel, HV/LV kind, label, standby/working value, unit, optional I0Set/RUp/RDWn, orphaned flag. |
| `daq_configuration` | Scan configuration and all digitizer/trigger fields. |
| `daq_runs` | Run status, label, comments, timestamps, data path, configuration FK. |
| `sensor_data` | Sensor name, JSONB payload, timestamp. |
| `app_settings` | Key/value JSONB application settings. |

### Migrations

Alembic is configured in `alembic.ini` / `alembic/env.py`; it reads
`DATABASE_URL` from the same settings as the app. `prestart.py` stamps a
database created by the old `create_all` startup as the baseline, then runs
`alembic upgrade head`. The first detector migration drops and recreates the
detector tables, so any detector configuration from before Alembic is discarded.

After changing a model, generate and review a migration, then restart:

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```

Migration files are committed. The container runs `prestart.py` on every start,
so a plain `docker compose ... up` applies pending migrations.

## Development

```bash
uv sync
uv run fastapi dev --host 0.0.0.0
```

The app listens on port 8000. It reads `.env` from the working directory.

## Production

```bash
uv sync --no-dev
uv run fastapi run --host 0.0.0.0 --port 8000
```

## Docker

```bash
docker compose --profile dev up backend-dev
docker compose --profile prod up backend-prod
```

The Compose service sets `DAQ_HOST=daq-dev` or `daq-prod`; everything else comes
from `.env`.

## Configuration

| Variable | Description |
|---|---|
| `SECRET_KEY` | JWT signing key. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Token lifetime. |
| `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME` | PostgreSQL connection. |
| `DATABASE_USER`, `DATABASE_PASSWORD` | Database credentials. |
| `DAQ_HOST`, `DAQ_PORT` | Internal DAQ address. |
| `DAQ_API_KEY` | Shared secret sent to the DAQ as `X-DAQ-Key`. |
| `SENSOR_API_KEY` | Shared secret sensors send as `X-API-Key`. |
| `FIRST_SUPERUSER`, `FIRST_SUPERUSER_PASSWORD`, `FIRST_SUPERUSER_EMAIL` | Initial admin account. Required; no defaults. |

`DATABASE_URL` and `DAQ_URL` are derived from these values.

## Startup behavior

- Creates missing tables and applies additive column migrations.
- Creates the first superuser if the account does not exist.
- Marks runs stuck in `running` as `failed` when the DAQ is reachable and does
  not report them as active. If the DAQ is unreachable, runs are left untouched.
