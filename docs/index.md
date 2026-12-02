---
title: LFNP DAQ
---

# LFNP DAQ

LFNP DAQ is a data acquisition system for particle detectors created by the team at Laboratório de Física Nuclear e Partículas (LFNP). It currently supports CAEN high-voltage power supplies and digitizers, runs automated scans, streams live waveforms to the browser, and stores the results on disk.

The plan for this system is add more hardware and create new workflows compatible with the development in detector physics labs. 

## What it does

- **Scans** — configure HV ramps or digitizer acquisitions, run them, monitor
  live, and download the data (CSV for HV, ROOT for waveforms).
- **Hardware** — register CAEN modules and channels, inspect status, and
  troubleshoot communication issues.
- **Sensors** — log environmental readings (temperature, humidity, pressure)
  from ESP32 sensors and chart their history.
- **Users** — authenticate with JWT, manage accounts and permissions.

## Documentation

- **[User Guide](guide/)** — task-oriented walkthrough of every page of the
  web interface.
- **[Backend](modules/backend.html)** — REST API, database schema,
  authentication.
- **[DAQ](modules/daq.html)** — scan engine, finite state machine, CAEN
  setup, output files.
- **[Frontend](modules/frontend.html)** — Svelte pages and components.

The root README (architecture, quick start, environment) lives on
[GitHub](https://github.com/kevimota/lfnp_daq/blob/main/README.md).

The same user guide is available inside the application at `/help`.
