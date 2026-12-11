# Detectors

Route: `/detectors`. Requires a login. Every logged-in user can configure and
operate detectors.

A **detector** is a named group of CAEN power-supply channels that belong to the
same physical detector, with two operator-defined setpoints per channel:

- **Standby** — the safe idle value.
- **ON** — the operating point used for data taking.

A channel is identified by its power supply plus slot and channel, exactly as
used on the [Hardware](hardware.md) page and in HV scans.

## Configure a detector

1. Open **Detectors** in the sidebar.
2. **New Detector** — enter a unique name, description, and notes.
3. Open the detector and stay on the **Configure** tab.
4. **Add Channel** — pick a power supply, slot, and channel, then set:
   - **Kind** — HV or LV;
   - **Label** — e.g. `Drift`, `GEM top`, `FEU 1`;
   - **Standby** and **ON** values;
   - **Unit** — e.g. `V`.
5. **Save**.

A physical channel can belong to one detector only; attaching it again is
rejected.

The **Advanced (optional)** section of the channel form sets the trip current
(`I0Set`) and the ramp-up/ramp-down rates (`RUp`/`RDWn`). They are written to
the hardware on every apply. Leave a field empty to keep the hardware value
unchanged.

Voltages are checked against the channel's voltage limit (SVMax) when you save,
so the DAQ must be reachable while editing channels. Saving only stores the
configuration. It never changes the hardware.

If a power supply is deleted on the Hardware page, its channels stay in the
detector marked **orphaned**. They are shown greyed out and cannot be controlled
until you edit or remove them.

## Control a detector

Open the detector and switch to the **Control** tab. The table polls every 3
seconds and shows, per channel:

| Column | Meaning                                        |
| ------ | ---------------------------------------------- |
| VSet   | Voltage setpoint currently held by the module. |
| VMon   | Measured voltage.                              |
| ISet   | Current-limit setpoint.                        |
| IMon   | Measured current.                              |
| Pw     | Output on or off.                              |
| Status | On, Off, Ramping, Tripped, or Error.           |

The detector badge summarizes the whole group, first match wins:

- **ON** — every channel is powered on and within 10 % of its ON value.
- **STANDBY** — every channel is powered on and within 10 % of its standby
  value.
- **RAMPING** — at least one powered channel is still ramping.
- **OFF** — at least one channel is powered off.
- **TRIP** — a channel is tripped (overcurrent, overvoltage, external trip).
- **ERROR** — no channel could be read, e.g. the DAQ is unreachable.
- **UNDEFINED** — channels are somewhere between setpoints.

## Bring the detector to Standby or ON

1. In **Control**, press **Go to Standby**, **Go to ON**, or **Power Off**.
2. Check the confirmation dialog, which lists every channel and its target
   value.
3. Confirm.

The dialog closes immediately; the ramp continues in the background and the
live table shows **RAMPING** until it settles. You can send another command
without waiting.

This is the only action that changes hardware.

Safety behaviour:

- Every target is validated against SVMax again before it is written. An
  out-of-range value is refused and no channel is changed by that request.
- Applying a state writes the optional `I0Set`/`RUp`/`RDWn` values that are
  configured, sets each channel's target, switches the output on, and waits
  until the measured value is within tolerance of the target.
- The module's own ramp rates are used. The DAQ waits for the ramp to finish
  and never jumps the voltage.
- Going to **ON** applies LV channels first, then HV. Going to **Standby** or
  **Off** applies HV first, then LV.
- Each channel reports its own result. If the first group does not settle, the
  next group is not applied, so high voltage is never raised on top of an LV
  fault.
- **Power Off** ramps channels to zero, then switches the output off. If a
  channel does not settle in time it is still switched off and the warning is
  reported.

Setting a detector to Standby or ON does not create a scan. Use
[Scans](scans.md) for data taking.
