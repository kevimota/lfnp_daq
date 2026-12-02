# Reference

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
run directory changes. See [Scan detail](scan-detail.md) for the Download tab.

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

## Module documentation

For deeper API details and hardware setup:

- <a href="https://github.com/kevimota/lfnp_daq/blob/main/backend/README.md" target="_blank" rel="noopener">Backend</a> —
  REST API, database, authentication.
- <a href="https://github.com/kevimota/lfnp_daq/blob/main/daq/README.md" target="_blank" rel="noopener">DAQ</a> — scan
  engine, FSM, CAEN setup, output files.
- <a href="https://github.com/kevimota/lfnp_daq/blob/main/frontend/README.md" target="_blank" rel="noopener">Frontend</a> —
  pages and components.
