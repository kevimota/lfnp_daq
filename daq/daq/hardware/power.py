import logging
from contextlib import ExitStack, contextmanager
from datetime import datetime, UTC

from caen_libs import caenhvwrapper as hv
from caen_libs._caenhvwrappertypes import SystemType, LinkType

_LOG = logging.getLogger("daq.power")


def is_not_present_error(exc: BaseException) -> bool:
    """Return True for CAEN HV "board/slot not present" errors.

    These are normally transient: the mainframe can momentarily report a
    board or channel as unavailable even though the link is healthy, so
    callers may retry instead of aborting the whole scan.

    The CAEN library may return a result code that the Python binding does
    not recognize (mapped to ``Error.Code.UNKNOWN``) while still reporting
    "Board not present" in the error text, so fall back to the message.
    """
    if isinstance(exc, hv.Error) and exc.code in (
        hv.Error.Code.NOTPRES,
        hv.Error.Code.SLOTNOTPRES,
    ):
        return True
    return "not present" in str(exc).lower()


#: CAEN HV errors that indicate a connection/session/system problem.  These
#: are retried (after disconnect + reconnect) instead of aborting a scan.
_TRANSIENT_HV_CODES = frozenset(
    {
        hv.Error.Code.SYSERR,
        hv.Error.Code.WRITEERR,
        hv.Error.Code.READERR,
        hv.Error.Code.TIMEERR,
        hv.Error.Code.DOWN,
        hv.Error.Code.NOTPRES,
        hv.Error.Code.SLOTNOTPRES,
        hv.Error.Code.NOSERIAL,
        hv.Error.Code.MEMORYFAULT,
        hv.Error.Code.SYSCONFCHANGE,
        hv.Error.Code.NODATA,
        hv.Error.Code.DEVALREADYOPEN,
        hv.Error.Code.TOOMANYDEVICEOPEN,
        hv.Error.Code.SOCKETERROR,
        hv.Error.Code.COMMUNICATIONERROR,
        hv.Error.Code.OS,
        hv.Error.Code.NOTCONNECTED,
        hv.Error.Code.LOGINFAILED,
        hv.Error.Code.LOGOUTFAILED,
    }
)


def _owns_connection(ps_iface) -> bool:
    """Return True unless a real CAEN interface already holds a session."""
    if "device" in getattr(ps_iface, "__dict__", {}):
        return ps_iface.device is None
    return True


@contextmanager
def ps_session(ps_iface):
    """Reuse an already-open CAEN session instead of logging in again.

    Callers that hold an outer session keep it open while nested helpers run;
    only the outer owner connects and disconnects.  Simulated/fake interfaces
    without a ``device`` attribute keep their normal connect/disconnect calls.
    """
    owns = _owns_connection(ps_iface)
    if owns:
        ps_iface.connect()
    try:
        yield ps_iface
    finally:
        if owns:
            ps_iface.disconnect()


@contextmanager
def ps_sessions(ps_interfaces: dict):
    """Hold one CAEN session per power supply for an entire operation."""
    with ExitStack() as stack:
        for ps_iface in ps_interfaces.values():
            stack.enter_context(ps_session(ps_iface))
        yield


def is_transient_hv_error(exc: BaseException) -> bool:
    """Return True for CAEN HV errors that may be cleared by reconnecting.

    Invalid parameters, out-of-range values, wrong credentials and other
    configuration errors are deliberately not retried: they would never
    succeed and should fail the scan.
    """
    if is_not_present_error(exc):
        return True
    return isinstance(exc, hv.Error) and exc.code in _TRANSIENT_HV_CODES


class CaenPSInterface:
    """Interface for CAEN power supply control."""

    def __init__(
        self,
        system_type: SystemType,
        link_type: LinkType,
        arg: str,
        username: str,
        password: str,
    ):
        self.system_type = system_type
        self.link_type = link_type
        self.arg = arg
        self.username = username
        self.password = password
        self.device: hv.Device | None = None

    def connect(self) -> bool:
        """Connect to the CAEN power supply device."""
        if self.device is not None:
            self.disconnect()
        self.device = hv.Device.open(
            self.system_type, self.link_type, self.arg, self.username, self.password
        )
        return True

    def disconnect(self):
        """Close the CAEN HV session, tolerating an already-lost link.

        ``caen_libs`` only clears its internal ``__opened`` flag after a
        successful ``deinit_system``.  If the connection has already dropped,
        ``close()`` raises ``NOTCONNECTED``; in that case we clear the flag
        ourselves so ``Device.__del__`` does not retry the failing deinit and
        emit an "Exception ignored" traceback at GC time.  The interface
        reference is always cleared so the next call can reconnect.
        """
        device = self.device
        if device is None:
            return
        try:
            device.close()
        except Exception as exc:
            _LOG.debug("CAEN HV close failed (already disconnected?): %s", exc)
            try:
                object.__setattr__(device, "_Device__opened", False)
            except Exception:
                pass
        finally:
            self.device = None

    def set_voltage(self, slot: int, channel: int, voltage: float) -> bool:
        """Set voltage on a specific slot and channel."""
        if self.device is None:
            return False
        else:
            self.device.set_ch_param(slot, [channel], "V0Set", voltage)
        return True

    def read_voltage(self, slot: int, channel: int) -> float:
        """Read voltage from a specific slot and channel."""
        if self.device is None:
            return -99.0
        else:
            [voltage] = self.device.get_ch_param(slot, [channel], "VMon")
            return voltage

    def read_current(self, slot: int, channel: int) -> float:
        """Read current from a specific slot and channel."""
        if self.device is None:
            return -99.0
        else:
            [current] = self.device.get_ch_param(slot, [channel], "IMon")
            return current

    def power_on(self, slot: int, channel: int) -> bool:
        """Power Channel On"""
        if self.device is None:
            return False
        else:
            self.device.set_ch_param(slot, [channel], "Pw", True)
        return True

    def power_off(self, slot: int, channel: int) -> bool:
        """Power Channel Off"""
        if self.device is None:
            return False
        else:
            self.device.set_ch_param(slot, [channel], "Pw", False)
        return True

    def set_current_limit(self, slot: int, channel: int, value: float) -> bool:
        """Set the overcurrent trip threshold (I0Set)."""
        if self.device is None:
            return False
        self.device.set_ch_param(slot, [channel], "I0Set", value)
        return True

    def set_ramp_rates(
        self,
        slot: int,
        channel: int,
        up: float | None,
        down: float | None,
    ) -> bool:
        """Set the ramp-up/ramp-down rates (RUp/RDWn)."""
        if self.device is None:
            return False
        if up is not None:
            self.device.set_ch_param(slot, [channel], "RUp", up)
        if down is not None:
            self.device.set_ch_param(slot, [channel], "RDWn", down)
        return True

    def read_status(self, slot: int, channel: int) -> dict:
        """Read status from a specific slot and channel."""
        if self.device is None:
            return {}
        else:
            [status] = self.device.get_ch_param(slot, [channel], "Status")
        return {
            "is_on": (status & (1 << 0)) != 0,
            "ramping_up": (status & (1 << 1)) != 0,
            "ramping_down": (status & (1 << 2)) != 0,
            "overcurrent": (status & (1 << 3)) != 0,
            "overvoltage": (status & (1 << 4)) != 0,
            "undervoltage": (status & (1 << 5)) != 0,
            "external_trip": (status & (1 << 6)) != 0,
            "HVMax": (status & (1 << 7)) != 0,
        }

    def read_voltage_limit(self, slot: int, channel: int) -> float:
        """Read the channel's voltage limit (SVMax)."""
        if self.device is None:
            self.connect()
        [vmax] = self.device.get_ch_param(slot, [channel], "SVMax")
        return vmax

    def read_channel_state(self, slot: int, channel: int) -> dict:
        """Read setpoints, measurements and status in one structure."""
        if self.device is None:
            self.connect()
        [vset] = self.device.get_ch_param(slot, [channel], "V0Set")
        [iset] = self.device.get_ch_param(slot, [channel], "I0Set")
        [vmon] = self.device.get_ch_param(slot, [channel], "VMon")
        [imon] = self.device.get_ch_param(slot, [channel], "IMon")
        status = self.read_status(slot, channel)
        return {
            "vset": vset,
            "iset": iset,
            "vmon": vmon,
            "imon": imon,
            "is_on": status["is_on"],
            "ramping": status["ramping_up"] or status["ramping_down"],
            "tripped": status["overcurrent"]
            or status["overvoltage"]
            or status["external_trip"],
            "status_raw": status,
        }

    def power_all_on(self, channels: list[dict]) -> bool:
        """Power on multiple channels simultaneously."""
        if not channels:
            return True
        if self.device is None:
            self.connect()
        for ch in channels:
            self.power_on(ch["slot"], ch["channel"])
        return True

    def power_all_off(self, channels: list[dict]) -> bool:
        """Power off multiple channels simultaneously."""
        if not channels:
            return True
        if self.device is None:
            self.connect()
        for ch in channels:
            self.power_off(ch["slot"], ch["channel"])
        return True

    def set_all_voltages(self, channels: list[dict]) -> bool:
        """Set multiple channels simultaneously."""
        if not channels:
            return True
        if self.device is None:
            self.connect()
        for ch in channels:
            self.set_voltage(ch["slot"], ch["channel"], ch["voltage"])
        return True

    def read_all_channels(self, channel_config: list[dict]) -> list[dict]:
        """Read voltage and current from multiple channels."""
        if not channel_config:
            return []
        results = []
        if self.device is None:
            self.connect()
        for ch in channel_config:
            results.append({
                "slot": ch["slot"],
                "channel": ch["channel"],
                "voltage": self.read_voltage(ch["slot"], ch["channel"]),
                "current": self.read_current(ch["slot"], ch["channel"]),
                "status": self.read_status(ch["slot"], ch["channel"]),
                "timestamp": datetime.now(UTC).isoformat(),
            })
        return results