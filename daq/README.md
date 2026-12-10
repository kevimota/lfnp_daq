# DAQ Engine

Standalone FastAPI service that controls CAEN hardware, runs scans, streams live
data, and writes the result files. The backend is the only client; it
authenticates with the shared `DAQ_API_KEY`.

- Framework: FastAPI
- Hardware: `caen_libs` (CAEN HV wrapper and digitizer library)
- Data root: `/data/daq/raw`
- Port: `8001`

## Architecture

```
ScanManager: dict[run_id, ScanContext]
  ├── DAQFSM                 state machine + run log
  ├── CaenPSInterface        CAEN HV bindings
  ├── CurrentScanner / DigitizerScan
  ├── DataWriter             CSV/ROOT files, configuration, progress
  ├── DataBroadcaster        WebSocket clients for live data
  └── asyncio.Task           background scan loop
```

Each run gets its own FSM, scanner, broadcaster, and task, so several runs can
be active at once as long as they do not share hardware channels or a
digitizer.

## Scan types

| Type | Class | What it does |
|---|---|---|
| `hv_scan` | `CurrentScanner` | Ramps HV through the voltage points and records power-supply samples. |
| `digitizer_scan` | `DigitizerScan` | Acquires digitizer waveforms; if points contain HV channels it also ramps and samples power, otherwise the power supply is left untouched. |

A digitizer scan with no voltage points still gets one acquisition point so the
waveforms are recorded once.

### FSM states

```
INITIALIZING
     │
     ▼
   HALTED ◄──────────────────────────────┐
     │                                   │
     ▼ (start)                           │
  CONFIGURING ────┐                      │
     │            │ (pause)              │
     ▼            ▼                      │
   WAITING      PAUSED ──(resume)──▶ CONFIGURING
     │
     ▼
  RECORDING ──(pause)──▶ PAUSED
     │
     ▼
  FINISHED / FAILED ──(stop)──▶ HALTED
```

| State | Meaning |
|---|---|
| `initializing` | FSM created. |
| `halted` | Ready to start, or stopped. |
| `configuring` | Applying HV and waiting for the ramp. |
| `waiting` | Waiting the configured settle time. |
| `recording` | Sampling power and/or acquiring waveforms. |
| `paused` | Paused by the user. |
| `finished` | All selected points completed. |
| `failed` | The scan hit an error; see `daq.log`. |

## Endpoints

All HTTP endpoints require `X-DAQ-Key: <DAQ_API_KEY>`. The backend adds it.

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Service status and active run IDs. |
| POST | `/daq/runs/{id}/start` | Start a run. Body optional: `{"start_point": N}` or `{"points": [0,2]}`. |
| POST | `/daq/runs/{id}/stop` | Stop the run. |
| POST | `/daq/runs/{id}/pause` | Pause the run. |
| POST | `/daq/runs/{id}/resume` | Resume from the current point. |
| DELETE | `/daq/runs/{id}` | Delete the run directory and cached ZIP. |
| GET | `/daq/runs/{id}/status` | Current FSM state and HV point. |
| GET | `/daq/runs/{id}/info` | FSM info. |
| GET | `/daq/runs/{id}/progress` | Per-point progress manifest. |
| GET | `/daq/runs/{id}/log` | `daq.log`. |
| GET | `/daq/runs/{id}/files` | File list with sizes. |
| GET | `/daq/runs/{id}/files/{name}` | Download one file. |
| GET | `/daq/runs/{id}/download` | Download the run ZIP (cached). |
| GET | `/daq/storage` | Disk usage of `/data/daq`. |
| POST | `/daq/digitizers/test` | Open one digitizer (`digitizer_id`). |
| POST | `/daq/digitizers/reset` | Reset one digitizer to defaults (`digitizer_id`). |
| POST | `/daq/digitizers/scan` | Enumerate devices (`connection_type`, `conet_node`, `vme_base_address`). |
| POST | `/daq/detector/apply` | Apply per-channel voltage targets with LV/HV ordering and ramp wait. |
| POST | `/daq/detector/off` | Ramp channels to zero, then power them off (HV first). |
| POST | `/daq/detector/status` | Read VSet/VMon/ISet/IMon and status for a channel list. |
| POST | `/daq/detector/limits` | Read the voltage limit (SVMax) for a channel list. |
| POST | `/daq/vme/scan` | Enumerate V1718 bridges on links 0–19. |
| POST | `/daq/vme/test` | Open one bridge (`link`). |
| POST | `/daq/vme/system_reset` | Assert SYSRES on the crate behind one bridge (`link`). |
| WS | `/ws/{id}` | Live data for one run. Requires the `x-daq-key` header. |

Examples:

```bash
DAQ=http://localhost:8001
KEY=your-daq-api-key

curl -H "X-DAQ-Key: $KEY" $DAQ/health

curl -X POST -H "X-DAQ-Key: $KEY" -H "Content-Type: application/json" \
  -d '{}' $DAQ/daq/runs/12/start

curl -H "X-DAQ-Key: $KEY" $DAQ/daq/runs/12/progress
curl -H "X-DAQ-Key: $KEY" $DAQ/daq/runs/12/files
curl -OJ -H "X-DAQ-Key: $KEY" $DAQ/daq/runs/12/download
```

The backend proxies all of these and adds browser authentication, so users
normally never call the DAQ directly.

## Detector control

The detector endpoints are used by the backend for the Detectors page. They are
independent of scans: each request carries the channel list, nothing is read
from the detector tables.

- `apply` validates every target against the channel voltage limit `SVMax` before writing
  anything, sets the target, switches the output on, then polls until the ramps
  finish (or `DETECTOR_RAMP_TIMEOUT_SECONDS`, default 300 s). A channel is only
  reported `done` when it is no longer ramping and its measured value is within
  tolerance of the target.
- Going to Working applies LV first, then HV. Going to Standby applies HV first,
  then LV. If a group does not reach its targets, the next group is not applied.
- Each channel result is returned separately (`done`, `error`, `tripped`,
  `timeout`). Nothing is rolled back automatically.
- `off` ramps targets to zero, waits, then switches `Pw` off. Even on a ramp
  timeout the channel is switched off and the warning is returned.
- `status` and `limits` are read-only.

Ramp polling settings:

| Variable | Description |
|---|---|
| `DETECTOR_RAMP_POLL_SECONDS` | Status poll interval (default `2`). |
| `DETECTOR_RAMP_TIMEOUT_SECONDS` | Maximum wait per group (default `300`). |

## CAEN setup

The DAQ image builds in two stages and installs the CAEN libraries from
`daq/caen-libs/`. Extract the vendor archives there before building:

```
daq/caen-libs/
├── CAENVMELib-<version>/
├── CAENComm-<version>/
├── CAENDigitizer-<version>/
└── CAENHVWrapper-<version>/
```

`install_CAEN.sh` runs each library's `lib/install_x64` and is invoked by the
Dockerfile. The image also installs `libssl1.1` (pinned by SHA256) because the
CAEN libraries link against it.

Host requirements:

- The container runs `privileged: true` with `/dev` and `/run/udev` mounted.
- USB VME bridges (A2818/A3818/V1718) need the `CAENUSBdrvB` kernel module built
  and loaded on the **host**; it is deliberately not installed in the image.
- Network-connected mainframes only need the address and credentials entered in
  the UI.

## Supported hardware

| Device | Notes |
|---|---|
| CAEN HV mainframes | SY1527, SY2527, SY4527, SY5527, N568, V65XX, N1470, V8100, N568E, DT55XX, FTK, DT55XXE, N1068, and the remaining CAEN system types. Link types: TCPIP, RS232, CAENET, USB, OPTLINK, USB_VCP, USB3, A4818. |
| DT5742 | Board model `18`, DRS4, 16 channels, 5/2.5/1/0.75 GS/s, TR0 fast trigger. |
| DT5743 | Board model `27`, SAMLONG, 8 channels, 3.2/1.6/0.8/0.4 GS/s, no TR0. |

The hardware form lists other digitizer models, but scan creation validates only
DT5742 and DT5743.

Transient CAEN HV errors ("board/slot not present", connection/session errors)
are retried: the scanner reconnects after 10 seconds and polls the ramp every 5
seconds. Cleanup retries the final HV state up to 3 times. If `end_voltage` is
below 100 V, channels are set to 15 V and then powered off; otherwise they are
left at `end_voltage`.

## Output

Each run is written to `/data/daq/raw/run_<id>/`:

| File | Contents |
|---|---|
| `power_data_point_<i>.csv` | One row per power sample. Columns: `timestamp`, `slot`, `channel`, `voltage`, `current`, `is_on`, `overcurrent`, `overvoltage`. |
| `digitizer_point_<i>.root` | Waveforms and metadata for a digitizer point. |
| `configuration.json` | The configuration used for the run. |
| `progress.json` | Per-point status, voltages, samples/triggers, timestamps. |
| `daq.log` | Timestamped FSM events, warnings, and failures. |

### ROOT layout

`digitizer_point_<i>.root` contains:

- `digitizer` — a TTree with one entry per waveform:
  - `event`, `timestamp`, `time_tag`, `start_cell`, `tdc`
  - `peak`, `baseline`, `charge` (dropped for boards that do not provide them)
  - `trigger_source`
  - `ch<n>` — waveform arrays for each enabled channel
  - `tr0_g<n>` — TR0 waveforms per group, only when TR0 digitizing is enabled
- `meta` — an RNTuple with run/point IDs, board model, serial, firmware, ADC
  bits, channels used, record length, trigger settings, trigger counts, input
  range, DC offset, sampling frequency, calibration flag, connection type, and
  the HV channels/voltages applied at that point.

### ZIP cache

Downloads are cached at `/data/daq/cache/run_<id>.zip` with a fingerprint
manifest next to it. The archive is rebuilt automatically when files in the run
directory change, so resumed or redone runs always download fresh data. Deleting
a run removes both the data directory and the cache.

## Environment

| Variable | Description |
|---|---|
| `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME` | PostgreSQL connection (the DAQ reads run/config rows). |
| `DATABASE_USER`, `DATABASE_PASSWORD` | Database credentials. |
| `DAQ_API_KEY` | Required. Requests without a matching `X-DAQ-Key` get `401`. |
| `DAQ_PORT` | Listen port (default `8001`). |
| `DAQ_LOG_LEVEL` | Log level (default `INFO`). |

`DAQ_API_KEY` is checked at startup; the service refuses to start without it.

## Development

```bash
uv sync
uv run uvicorn daq.main:app --host 0.0.0.0 --port 8001 --reload
```

## Production

```bash
uv sync --no-dev
uv run uvicorn daq.main:app --host 0.0.0.0 --port 8001
```

## Docker

```bash
docker compose --profile dev up daq-dev
docker compose --profile prod up daq-prod
```

Compose mounts `./daq-data` at `/data/daq/` and binds the port to
`DAQ_BIND_ADDR` (default `127.0.0.1`).
