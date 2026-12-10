# LFNP DAQ

Data acquisition system for LFNP particle detectors. It controls CAEN
high-voltage power supplies and CAEN digitizers, runs automated scans, streams
live data to the browser, and stores the results on disk.

## Architecture

```
frontend/    Svelte 5 + SvelteKit + DaisyUI v5 + Tailwind CSS v4
backend/     FastAPI + SQLModel + PostgreSQL (auth, users, orchestration)
daq/         FastAPI (standalone) + caen_libs (hardware control, FSM, data)
```

```
Browser ──REST/JWT──▶ Backend ──REST/X-DAQ-Key──▶ DAQ ──▶ CAEN hardware
   │                    │                          │
   └──WebSocket─────────┘◀─────────WebSocket──────┘
                        │
                  PostgreSQL
```

- **Frontend** talks to the **backend** via REST, authenticated with a JWT.
- **Backend** owns authentication, users, scan configurations, run records, and
  proxies scan control and downloads to the **DAQ**.
- **DAQ** runs the scan, controls the CAEN hardware through `caen_libs`, and
  broadcasts live data per run over a WebSocket (proxied by the backend).
- Data is written to the shared volume at `/data/daq/raw/run_<id>/`.

## Quick start

1. Download the CAEN libraries from the
   [CAEN website](https://www.caen.it/subfamilies/software-libraries/) and
   extract them under `daq/caen-libs/`:
   - `CAENVMELib*`
   - `CAENComm*`
   - `CAENDigitizer*`
   - `CAENHVWrapper*`

   The DAQ image installs them with `daq/install_CAEN.sh`. USB VME bridges also
   need the `CAENUSBdrvB` kernel module on the **host** (not in the container).

2. Create the environment file and set every required value:

   ```bash
   cp .env_reference .env
   ```

   At minimum set `SECRET_KEY`, `DATABASE_USER`, `DATABASE_PASSWORD`,
   `DAQ_API_KEY`, `SENSOR_API_KEY`, and the three `FIRST_SUPERUSER*` values.
   Generate a key with `openssl rand -hex 32`.

3. Start the development stack:

   ```bash
   docker compose --profile dev up -d
   ```

| Service | URL |
|---|---|
| Frontend | <http://localhost:5173> |
| Backend API | <http://localhost:8000> |
| DAQ API (loopback only) | <http://localhost:8001> |
| PostgreSQL | `localhost:5432` |

The first admin is created from `FIRST_SUPERUSER`, `FIRST_SUPERUSER_PASSWORD`,
and `FIRST_SUPERUSER_EMAIL` the first time the backend starts. Change that
password from **Profile** after the first login.

For production use `docker compose --profile prod up -d` (frontend on port
3000). The DAQ container needs `privileged: true`, `/dev`, and `/run/udev` to
reach the hardware; this is already configured in `docker-compose.yml`.

## Environment variables

Values are read from `.env` (see `.env_reference`).

| Variable | Description |
|---|---|
| `SECRET_KEY` | JWT signing key. Use a long random value. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT lifetime in minutes. |
| `DATABASE_HOST` | PostgreSQL host (`postgresql` inside Compose). |
| `DATABASE_PORT` | PostgreSQL port (default `5432`). |
| `DATABASE_NAME` | Database name (default `lfnp_daq`). |
| `DATABASE_USER` / `DATABASE_PASSWORD` | Database credentials. |
| `DAQ_PORT` | DAQ listen port (default `8001`). |
| `DAQ_HOST` | DAQ hostname used by the backend (`daq-dev` / `daq-prod`, set in Compose). |
| `DAQ_API_KEY` | Shared secret the backend sends to the DAQ as `X-DAQ-Key`. |
| `DAQ_BIND_ADDR` | Host interface for the DAQ port (default `127.0.0.1`). |
| `DAQ_LOG_LEVEL` | DAQ log level (default `INFO`). |
| `SENSOR_API_KEY` | Shared secret sensors send as `X-API-Key`. |
| `PUBLIC_API_URL` / `PUBLIC_API_PORT` | Browser-facing backend URL and port. |
| `FIRST_SUPERUSER` / `FIRST_SUPERUSER_PASSWORD` / `FIRST_SUPERUSER_EMAIL` | Initial admin account. Required. |
| `DEV_PORT` / `PROD_PORT` | Frontend host ports (defaults `5173` / `3000`). |
| `UID` / `GID` | Host user for the dev frontend container. |

`DATABASE_URL` and `DAQ_URL` are derived from the values above; they are not
read directly.

## Using the system

The sidebar has **Overview**, **Scans**, **Hardware**, **Detectors**, **Sensors**,
and **Help**. **Profile**, **Settings** (admin), and **Admin** (admin) are in the
avatar menu.

| Route | Purpose | Access |
|---|---|---|
| `/` | Dashboard: sensor charts, running scans, power supplies, recent runs, health, disk. | Public (data needs login) |
| `/scans` | Paginated run list, search, New Scan. | Login |
| `/scans/<id>` | Monitor / Log / Edit / Download for one run. | Login |
| `/hardware` | CAEN power supply and digitizer management. | Login |
| `/detectors` | Group HV/LV channels and switch them between Standby and Working. | Login |
| `/sensors` | Sensor history charts. | Public |
| `/settings` | Overview chart configuration. | Admin |
| `/profile` | Own account and password. | Login |
| `/admin` | User management. | Admin |
| `/help` | This documentation inside the app. | Public |

A task-oriented walkthrough of every page, including ESP32 sensor and `curl`
examples, is in the
[user guide](frontend/src/lib/content/guide/index.md) — also rendered at
`/help` and published at <https://kevimota.github.io/lfnp_daq/>.

## Data flow

1. A user creates a scan on **Scans**; the backend stores the configuration and
   the run (status `created`) in PostgreSQL.
2. Starting the run proxies the request to the DAQ, which creates an FSM and a
   scanner for that run.
3. The scanner iterates through the voltage points: set voltage → wait for ramp
   → wait → record → next point.
4. Power samples are written to CSV and, for digitizer scans, waveforms to ROOT;
   both are broadcast live through the backend WebSocket proxy.
5. On completion, stop, or failure, the DAQ updates the run status and writes
   the log and progress manifest.

Run files live in `/data/daq/raw/run_<id>/`; cached ZIP downloads live in
`/data/daq/cache/`.

## Module documentation

- [backend/README.md](backend/README.md) — REST API, database tables, auth.
- [daq/README.md](daq/README.md) — scan engine, FSM, CAEN setup, output files.
- [frontend/README.md](frontend/README.md) — pages, components, development.
- [User guide](frontend/src/lib/content/guide/index.md) — operator instructions.

## License

See [LICENSE](LICENSE).
