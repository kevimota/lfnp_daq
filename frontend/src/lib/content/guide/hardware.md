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

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/hardware-power.png</code><br>
  Hardware page showing the power-supply table.
</div>

## CAEN digitizers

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
  <code>../help-assets/hardware-digitizer.png</code><br>
  Hardware page showing the digitizer table and the Test button.
</div>

Registered hardware is used when creating a scan; see [Scans](scans.md).
