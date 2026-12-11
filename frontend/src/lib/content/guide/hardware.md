# Hardware page

Route: `/hardware`. Requires a login.

## CAEN power supplies

The table shows the registered power supplies: name, system type, link type,
argument, and username. Passwords are never returned by the API.

- **New Power Supply / Edit** — name, system type (SY1527, SY2527, SY4527,
  SY5527, N568, V65XX, …), link type (TCPIP, RS232, CAENET, USB, OPTLINK,
  USB_VCP, USB3, A4818), argument (IP address or connection string), username,
  and password.
- **Delete** — removes the power supply and unlinks it from scan configurations.
  Existing configurations keep their other settings.

![Power-supply table.](../help-assets/hardware-power.png)

## CAEN digitizers

The table shows name, board model, connection type, argument, conet node, VME
base address, and comment.

- **New Digitizer / Edit** — name, board model (DT5742, DT5743, and the
  N6742/N6743/V1742/V1743 variants), connection type (USB, OPTICAL_LINK,
  USB_A4818, ETH_V4718, USB_V4718), argument, conet node, VME base address, and
  a comment.
- **Test** — opens the device and reports the model, serial number, and link
  used, or an error hint.
- **Reset** (Zap icon) — resets the digitizer to factory defaults. This stops
  any active acquisition and discards its current configuration; it asks for
  confirmation first.
- **Scan Connected Digitizers** — enumerates devices on links 0–19 and lets you
  copy a detected link into a new digitizer.
- **Delete** — removes the digitizer and unlinks it from configurations.

![Digitizer table.](../help-assets/hardware-digitizer.png)

## CAEN VME bridges

The table shows name, USB link, and comment.

- **New Bridge / Edit** — name, USB link, and a comment.
- **Test** — opens the bridge and reports firmware/driver releases and the
  rotary-switch setting. Devices that open but report firmware `0.x` are
  rejected as non-bridges.
- **Reset** (Zap icon) — asserts SYSRES on the VME crate. This resets every
  board in the crate; it asks for confirmation first.
- **Scan Connected Bridges** — enumerates V1718 bridges on links 0–19 and lets
  you copy a detected link into a new bridge. Devices with invalid firmware
  (e.g. digitizers that open as VME links) are skipped.
- **Delete** — removes the bridge.

Registered hardware is used when creating a scan; see [Scans](scans.md).
