# VME modules

Python drivers for the CAEN VME modules used by the DAQ engine. They live in
`daq/daq/hardware/vme/` and are built on `caen_libs.caenvme`; the V1718 USB
bridge is the only VME controller, and each module driver talks through it.

```python
from daq.hardware.vme import (
    V1718Bridge,
    V965Driver,
    V1190Driver,
    V1290Driver,
    EdgeMode,
    Resolution,
    PairLeadingResolution,
    PairWidthResolution,
)
```

## Modules

| Module | Driver | Role |
|---|---|---|
| V1718 / VX1718 | `V1718Bridge` | USB-to-VME bridge. Owns the crate link, VME cycles, front-panel I/O, two pulsers, and a scaler. |
| V965 / V965A | `V965Driver` | Dual-range multievent QDC. 16 (V965) or 8 (V965A) charge-integrating channels. |
| V1190A / V1190B | `V1190Driver` | Multihit TDC. 128 channels / 4 TDCs (A) or 64 channels / 2 TDCs (B). |
| V1290A / V1290N | `V1290Driver` | Multihit TDC. 32 channels / 4 TDCs (A) or 16 channels / 2 TDCs (N), with 25 ps mode. |

### Addressing

VME modules are accessed by absolute 32-bit address. The base address is set on
the module (rotary switches or crate slot) and passed to the driver:

```python
with V1718Bridge(1) as bridge:
    qdc = V965Driver(bridge, 0xDD000000)
    tdc = V1290Driver(bridge, 0x00FF0000)
```

The bridge uses A32 user data cycles by default. Pass address modifiers to
`V1718Bridge(...)` when a crate requires A24 or supervisory access:

```python
from caen_libs.caenvme import AddressModifiers as AM

bridge = V1718Bridge(1, am_data=AM.A24_U_DATA, am_blt=AM.A24_U_BLT)
```

### Requirements

- `CAENVMELib` and `CAENComm` must be installed (see `daq/README.md`).
- A V1718 needs the `CAENUSBdrvB` kernel module on the **host**, not in the
  container, plus the usual udev permissions.
- The USB link is exclusive: only one process may open a given link index.

## V1718 bridge

`V1718Bridge(link)` opens link index `link` (0, 1, …) when used as a context
manager or via `open()`. Closing releases the link.

```python
with V1718Bridge(1) as bridge:
    print(bridge.fw_release())
    value = bridge.read16(0x00FF0000)
```

### VME cycles

| Method | Description |
|---|---|
| `read16(addr)`, `read32(addr)` | Single D16/D32 read. |
| `write16(addr, value)`, `write32(addr, value)` | Single D16/D32 write. |
| `rmw16(addr, value)` | Read-modify-write D16 cycle. |
| `read_many(addrs, widths=None)` | Block of reads; widths default to D16. |
| `write_many(addrs, values, widths=None)` | Block of writes; widths default to D16. |
| `blt_read(addr, n_words, fifo=True, mblt=False)` | BLT/MBLT read of 32-bit words. `fifo=True` uses the FIFO variant. |
| `blt_write(addr, words, mblt=False)` | BLT/MBLT write. |
| `ado_cycle(addr, handshake=False)` | ADO/ADOH cycle. |
| `system_reset()` | VME system reset. |

### Status and identification

`read_status()` returns a dict with `sysres`, `sysctrl`, `dtack`, `berr`,
`dip0`–`dip4`, and `usb_high_speed`. `read_rotary_switches()` returns the
internal base-address switches (`0x36`).

### Bus settings

| Method | Values |
|---|---|
| `set_arbiter` / `get_arbiter` | `ArbiterTypes.PRIORIZED`, `ROUNDROBIN` |
| `set_requester` / `get_requester` | `RequesterTypes.FAIR`, `DEMAND` |
| `set_release` / `get_release` | `ReleaseTypes.RWD`, `ROR` |
| `set_bus_req_level` / `get_bus_req_level` | `BusReqLevels.BR0`–`BR3` |
| `set_timeout` / `get_timeout` | `VMETimeouts.T50_US`, `T400_US` |
| `set_fifo_mode` / `get_fifo_mode` | `True` enables FIFO mode |

### Front-panel I/O

The front panel has two inputs (`I0`, `I1`) and five outputs (`O0`–`O4`). The
signal level (NIM or TTL) is selected with DIP switch `PROG_4` on the bridge.
Each line has a front-panel LED.

#### Inputs

`configure_input(inp, polarity, led)` configures `I0` or `I1`
(`InputSelect.I0`, `InputSelect.I1`). `polarity` is `IOPolarity.DIRECT`
(active-high) or `INVERTED` (active-low); `led` is `LEDPolarity.ACTIVE_HIGH` or
`ACTIVE_LOW` and controls the matching LED. `get_input_conf(inp)` reads the
settings back.

`read_input_lines()` returns the input register (`0x08`) as a bitmask:

| Bit | Signal |
|---|---|
| 0 | `IN0` level |
| 1 | `IN1` level |
| 2 | `IN0 OR IN1` |
| 3 | Pulser A output |
| 4 | Pulser B output |
| 5 | Scaler end-of-count pulse |
| 6 | Location monitor |

To poll a busy line, configure the input and test its bit:

```python
from caen_libs.caenvme import InputSelect, IOPolarity

bridge.configure_input(InputSelect.I0, polarity=IOPolarity.DIRECT)
busy = bool(bridge.read_input_lines() & 0x01)
```

#### Outputs

`configure_output(out, polarity, led, source)` configures `O0`–`O4`
(`OutputSelect`). `polarity` is `IOPolarity.DIRECT` or `INVERTED`; `led` is
`LEDPolarity.ACTIVE_HIGH` or `ACTIVE_LOW`.

`source` is an `IOSources` value:

| Value | Meaning |
|---|---|
| `MANUAL_SW` | Software-controlled level. |
| `INPUT_SRC_0`, `INPUT_SRC_1` | Front-panel input 0 or 1. |
| `COINCIDENCE` | Coincidence of the inputs. |
| `VME_SIGNALS` | VME bus signals. |
| `MISC_SIGNALS` | Miscellaneous source; on the V1718 this routes a pulser to an output. |
| `SCALER_END` | Scaler end-of-count pulse. |
| `PULSER_V3718A`, `PULSER_V3718B` | V3718 only. On a V1718 these are invalid. |

To drive an output from software, configure it with `source=IOSources.MANUAL_SW`
and use `set_output_lines(mask)`, `clear_output_lines(mask)`, or
`pulse_output_lines(mask)`. Bits follow `OutputSelect`: bit 0 is `O0`.

To emit a pulse at the end of a scaler gate, select `SCALER_END`:

```python
from caen_libs.caenvme import IOSources, OutputSelect

bridge.configure_output(OutputSelect.O0, source=IOSources.SCALER_END)
```

For a V1718 pulser loopback, route the output with `MISC_SIGNALS`:

```python
from caen_libs.caenvme import IOSources, OutputSelect

bridge.configure_output(OutputSelect.O0, source=IOSources.MISC_SIGNALS)
```

### Pulsers

```python
from caen_libs.caenvme import IOSources, PulserSelect, TimeUnits

bridge.configure_pulser(
    PulserSelect.A,
    period=25,
    width=1,
    unit=TimeUnits.T410_US,
    n_pulses=0,
    start=IOSources.MANUAL_SW,
    reset=IOSources.MANUAL_SW,
)
bridge.start_pulser(PulserSelect.A)
bridge.stop_pulser(PulserSelect.A)
```

| Parameter | Meaning |
|---|---|
| `pulser` | `PulserSelect.A` or `B`. |
| `period`, `width` | Integer counts in the selected time unit. |
| `unit` | `T25_NS` (25 ns), `T1600_NS` (1.6 µs), `T410_US` (410 µs), `T104_MS` (104 ms), `T25_US` (25 µs). |
| `n_pulses` | Number of pulses; 0 means no count limit. |
| `start`, `reset` | `IOSources` that start/reset the pulser. |

`get_pulser(pulser)` reads the configuration back.

### Scaler

```python
from caen_libs.caenvme import IOSources

bridge.configure_scaler(
    limit=1023,
    auto_reset=True,
    hit=IOSources.INPUT_SRC_0,
    gate=IOSources.MANUAL_SW,
    reset=IOSources.MANUAL_SW,
)
bridge.reset_scaler_count()
bridge.enable_scaler_gate()
count = bridge.read_scaler_count()
bridge.disable_scaler_gate()
```

| Parameter | Meaning |
|---|---|
| `limit` | 10-bit end-count limit (0–1023); 0 is used for a free-running counter. |
| `auto_reset` | Reset the count when `limit` is reached. |
| `hit` | Input counted: `INPUT_SRC_0`, `INPUT_SRC_1`, `COINCIDENCE`, `VME_SIGNALS`, `MISC_SIGNALS`, `SCALER_END`, or `MANUAL_SW`. |
| `gate` | Source that gates counting. |
| `reset` | Source that clears the count. |

The bridge translates `hit=INPUT_SRC_0` to `COINCIDENCE` internally because
CAENVMELib maps only `cvCoincidence` to the input-mux bit that selects Input 0
on the V1718. `get_scaler()` translates the readback back to `INPUT_SRC_0`.

Other scaler controls: `set_scaler_mode` (`ScalerMode.GATE_MODE`,
`DWELL_TIME_MODE`, `MAX_HITS_MODE`), `set_scaler_source` (`ScalerSource.IN0`,
`IN1`, `DTACK`, `BERR`, `DS`, `AS`, `SW`, `FP_BUTTON`, `COINC`, `INOR`, with
`gate=`, `clear=`, or `start=` selecting the destination),
`set_scaler_continuous_run` (`ContinuosRun.ON`/`OFF`), `set_scaler_max_hits`,
`set_scaler_dwell_time`, and the software start/stop/reset helpers.

### Other bridge features

| Method | Description |
|---|---|
| `read_register(reg)` / `write_register(reg, value)` | Internal V1718 register access. |
| `set_location_monitor(addr, am, write=True, lword=True, iack=False)` | Fire `LM_OUT` on a matching VME cycle. |
| `read_display()` | Read the front-panel display. |
| `irq_check()`, `irq_enable(mask)`, `irq_disable(mask)`, `irq_wait(mask, timeout_ms)`, `iack_cycle(level)` | VME interrupt handling. |
| `set_bits(addr, mask)` / `clear_bits(addr, mask)` | CAEN Bit Set / Bit Clear register helpers. |

## V965 / V965A QDC

`V965Driver(bridge, base_address, model=None)` opens one QDC. `identify()`
reads the configuration ROM, checks board ID `0x03C5`, and uses Status
Register 2 (`CSEL/DSEL`) to distinguish the 16-channel V965 (`0x2`) from the
8-channel V965A (`0xE`).

```python
from daq.hardware.vme import V965Driver

qdc = V965Driver(bridge, 0xDD000000)
info = qdc.identify()
print(info["model"], info["n_channels"])
```

`model` may be passed explicitly if the ROM is unreadable; the board ID is
still checked.

### Configuration

`configure(cfg)` validates the whole dict before writing anything, then applies
a software reset and data reset.

| Key | Type / values | Default | Meaning |
|---|---|---|---|
| `iped` | int 60–255 | not written | Input pedestal current. Values below 60 are rejected because they invert the integrator. |
| `geo` | int 0–31 | not written | Geographical address. |
| `crate_number` | int 0–255 | not written | Crate number written to the crate-select register. |
| `fast_clear_us` | float 7.0–38.5 | not written | Fast-clear window in microseconds, in 1/32 µs steps. |
| `event_trigger` | int 0–65535 | not written | Event trigger setting. |
| `interrupt_level` | int 0–7 | not written | VME interrupt level. |
| `interrupt_vector` | int 0–255 | not written | VME interrupt vector. |
| `channels` | list of dicts | empty | Per-channel settings; see below. |
| `threshold_step` | 2 or 16 | 16 | Threshold step mode. |
| `zero_suppression` | bool | `True` | Suppress below-threshold channels. |
| `overflow_suppression` | bool | `True` | Suppress overflowed channels. |
| `sliding_scale` | bool | `True` | Enable sliding-scale correction. |
| `slide_sub` | bool | `False` | Subtract the sliding-scale pedestal. |
| `empty_enable` | bool | `False` | Emit empty events. |
| `auto_incr` | bool | `True` | Automatic event-number increment. |
| `all_triggers` | bool | `True` | Accept all triggers. |
| `offline` | bool | `False` | Keep the module offline. |
| `test_acq` | bool | `False` | Enable test acquisition mode. |
| `slide_constant` | int 0–0xFFF | not written | Sliding-scale constant. |
| `block_transfer` | dict | all `False` | `blkend`, `berr_enable`, `align64` booleans. |

Each `channels` entry:

| Key | Type / values | Meaning |
|---|---|---|
| `channel` | int 0–15 (V965) or 0–7 (V965A) | Channel number. |
| `threshold_high` | int 0–255 | High-range threshold. |
| `threshold_low` | int 0–255 | Low-range threshold. |
| `kill` | bool | Set the kill bit for this channel. |

`window_us` is accepted by validation (7.0–38.5) for compatibility but is not
written by `configure()`; use `fast_clear_us`.

```python
qdc.configure({
    "iped": 180,
    "fast_clear_us": 10.0,
    "threshold_step": 16,
    "empty_enable": True,
    "channels": [
        {"channel": 0, "threshold_high": 100, "threshold_low": 20},
    ],
})
```

Direct helpers: `set_iped`, `get_iped`, `set_threshold(channel, value,
high_range=True, kill=False)`, `set_fast_clear_window(us)`,
`set_crate_number(n)`, `set_block_transfer(...)`, `set_interrupt(level,
vector)`, `set_event_trigger(n)`, and `set_geo(geo)`.

### Acquisition and readout

| Method | Description |
|---|---|
| `software_reset()` | Single-shot reset (`0x1016`). |
| `clear_data()` | Assert the data reset, release it via Bit Clear 2, then reset the event counter (`0x1040`). |
| `trigger()` | Software conversion (`SW COMM`). |
| `read_status()` | Dict with `data_ready`, `global_data_ready`, `busy`, `global_busy`, `purged`, `evrdy`, `buffer_empty`, `buffer_full`. |
| `data_ready()` | Single `DREADY` check. |
| `event_counter()` | Reads the 24-bit event counter. On some firmware this does not reset and is not reliable; use the counter in each decoded event instead. |
| `set_test_mode(enabled)` | Enable/disable acquisition test mode (Bit 6 of Bit Set 2). |
| `load_test_event(words)` | Load exactly 32 test words using the manual's set/clear/set sequence; leaves test mode on. |
| `read_raw_d32(n_words=1088)` | D32 readout, stops at the first not-valid word. |
| `read_raw_blt(max_words=1088, mblt=False)` | BLT readout. |
| `decode(words)` | Decode raw 32-bit words. |
| `read_events(blt=True, max_words=1088)` | Read and decode in one call. |

Decoded `V965Event` fields: `geo`, `crate`, `counter`, `hits`.
`V965Hit` fields: `channel`, `high_range`, `adc` (12-bit), `under_threshold`,
`overflow`.

## V1190 / V1290 TDC

`V1190Driver(bridge, base_address, model=None)` and
`V1290Driver(bridge, base_address, model=None)` share one implementation.
`identify()` checks the ROM board ID (`0x04A6` for V1190, `0x050A` for V1290)
and the ROM `vers` byte, then sets the exact variant:

| Model | Channels | TDCs | Resolutions | ROM `vers` |
|---|---|---|---|---|
| V1190A | 128 | 4 | 100, 200, 800 ps | `0x00` |
| V1190B | 64 | 2 | 100, 200, 800 ps | `0x01` |
| V1290A | 32 | 4 | 25, 100, 200, 800 ps | `0x00` |
| V1290N | 16 | 2 | 25, 100, 200, 800 ps | `0x02` |

`identify()` returns the ROM fields plus `model`, `n_channels`, and `n_tdcs`.

### Configuration

`configure(cfg)` validates the dict first, then applies a software clear and
configures acquisition, resolution, trigger window, channel mask, and the
optional settings.

| Key | Type / values | Default | Meaning |
|---|---|---|---|
| `trigger_matching` | bool | `True` | `True` = trigger matching; `False` = continuous storage. |
| `resolution_ps` | `Resolution` or int: 25/100/200/800 | 100 | Read resolution / leading-trailing LSB. V1190 supports 100/200/800; V1290 also 25. |
| `edge_mode` | `EdgeMode`: `PAIR`, `TRAILING`, `LEADING`, `BOTH` | `LEADING` | Edge detection mode. Use the enum; the default is leading edge. |
| `pair_leading_resolution_ps` | `PairLeadingResolution` or int | required in pair mode | Values: 100, 200, 400, 800, 1600, 3120, 6250, 12500 ps. |
| `pair_width_resolution_ps` | `PairWidthResolution` or int | required in pair mode | Values: 100, 200, 400, 800, 1600, 3200, 6250, 12500, 25000, 50000, 100000, 200000, 400000, 800000 ps. |
| `dead_time_ns` | 5, 10, 30, 100 | not written | Channel dead time between hits. |
| `tdc_header_trailer` | bool | `True` | Include TDC header/trailer words in readout. |
| `error_mark` | bool | `True` | Mark TDC errors. |
| `error_bypass` | bool | `False` | Bypass a TDC after an error. |
| `error_types` | int 0–0x7FF | not written | Enable mask of TDC internal error types. |
| `max_hits_per_event` | int 0–255 | not written | Maximum hits stored per event. |
| `fifo_size` | int 0–7 | not written | Effective readout FIFO size. |
| `window_width_ns` | float, 0 < w ≤ 51200 | 500 | Trigger match window width. |
| `window_offset_ns` | float, −51200…51200 | −1000 | Trigger match window offset relative to the trigger. |
| `extra_search_ns` | float | not written | Extra search margin. |
| `reject_margin_ns` | float | not written | Reject margin. |
| `subtract_trigger_time` | bool | `False` | Reference hit times to the start of the match window instead of the latest bunch reset. |
| `trigger_configuration` | any | not written | If set, read back and log the trigger configuration after programming. |
| `channel_enable_mask` | int | all channels | Channel enable bit mask. Bits beyond the variant are rejected. |
| `enabled_channels` | list of int | all channels | Alternative to the mask. |
| `global_offset` | `[coarse, fine]`, 0–65535 each | not written | Global coarse/fine offset. |
| `channel_adjust` | dict `{channel: 0–255}` | not written | Per-channel fine adjustment. |
| `rc_adjust` | dict `{tdc: 0–0xFFF}` | not written | V1290 only; RC delay-line adjustment. |
| `geo` | int 0–31 | not written | Geographical address. |
| `interrupt_level` | int 0–7 | not written | VME interrupt level. |
| `interrupt_vector` | int 0–255 | not written | VME interrupt vector. |
| `almost_full` | int 0–65535 | not written | Almost-full threshold. |
| `blt_event_number` | int 0–31 | not written | Events per BLT. |
| `out_prog` | int 0–0xFFF | not written | Output program register. |
| `control` | dict of bool | none | Control-register flags: `berr_enable`, `term`, `term_sw`, `empty_event`, `align64`, `compensation`, `test_fifo`, `read_comp`, `event_fifo`, `ett_tag`. |

`window_width_ns` and `window_offset_ns` are encoded on 12 bits with a 25 ns
LSB. The validator accepts a window that either straddles the trigger
(`width + offset ≤ 1000 ns`) or lies entirely before it (`offset < 0` and
`width < |offset|`).

```python
from daq.hardware.vme import EdgeMode, Resolution, V1290Driver

tdc = V1290Driver(bridge, 0x00FF0000)
tdc.configure({
    "trigger_matching": True,
    "resolution_ps": Resolution.T100,
    "edge_mode": EdgeMode.LEADING,
    "window_offset_ns": -100,
    "window_width_ns": 500,
    "subtract_trigger_time": True,
    "enabled_channels": [0, 1],
})
```

### Pair mode

Pair mode measures the leading-edge arrival time and the pulse width in one
word. It requires both pair resolutions and is selected with
`edge_mode=EdgeMode.PAIR`.

- Leading time uses `pair_leading_resolution_ps`; width uses
  `pair_width_resolution_ps`.
- V1290 pair mode is not available at 25 ps. V1190 pair mode uses a base
  resolution of 100, 200, or 800 ps.
- The decoded word stores the pulse width in bits `[18:12]` and the leading
  time in bits `[11:0]`. The 800 ps pair split is kept as-is and should be
  checked against a known pulse if used.

### Trigger-time subtraction

With `subtract_trigger_time=False` the hit times are referred to the latest
bunch reset, so trigger-relative times carry the full coarse range. With
`subtract_trigger_time=True` they are referred to the start of the match
window, which is normally what you want for a stable trigger-relative
measurement. The decoded time does not include the configured window offset;
subtract it in analysis if you need the time relative to the trigger itself.

### Readout and decoding

| Method | Description |
|---|---|
| `read_raw_d32(n_words=16384)` | D32 readout from the output buffer, stops at filler or a global trailer. |
| `read_raw_fifo_d32(n_words=16384)` | D32 readout from the event FIFO. |
| `read_raw_blt(max_bytes=65536, mblt=False)` | BLT/MBLT readout. |
| `decode(words)` | Decode 32-bit words with the configured variant and mode. |
| `read_events(blt=True, max_bytes=65536)` | Read and decode in one call. |

Decoded `TDCEvent` fields: `geo`, `counter`, `hits`, `errors`,
`trigger_time_tag_raw`, `trigger_time_tag_ps`, `status`, `word_count`.
`TDCHit` fields: `channel`, `time_ps`, `raw_measurement`, `trailing`,
`width_ps`, `raw_width`, `raw_word`, `tdc`, `event_id`, `bunch_id`.

`trigger_time_tag_raw` is in 25 ns units; `trigger_time_tag_ps` is the same
value in picoseconds. `raw_word` is the exact 32-bit word as read.

Measurement widths handled by the decoder:

| Variant | Resolution | Measurement bits |
|---|---|---|
| V1290 | 25 ps | 21 |
| V1290 | 100/200 ps | 19 |
| V1290 | 800 ps | 17 |
| V1190 | 100/200/800 ps | 19 |

### Variant notes

- At 25 ps each TDC chip exposes 8 very-high-resolution channels: 16 total on a
  V1290N and 32 on a V1290A. The driver enables physical channels with the
  normal `44xx` pattern.
- The `460n`/`0x11111111` pattern is for the lower-resolution modes, where each
  physical input is one HPTDC channel and the other 24 channels per chip must
  be disabled. The current driver keeps the normal `44xx` pattern at lower
  resolutions, so those unwired channels remain enabled.
- The V965 event counter readback is unreliable on some firmware; use the
  counter carried by each decoded event.
