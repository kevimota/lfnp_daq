import asyncio
import os
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from caen_libs._caenhvwrappertypes import LinkType, SystemType

from ..core.db import CaenPS, get_session
from ..detector_logic import is_settled, is_tripped, kind_order, validate_setpoint
from ..hardware import CaenPSInterface, is_transient_hv_error

#: Interval between ramp-status polls and the total wait before a group is
#: reported as not settled. The CAEN module keeps ramping at its own configured
#: rate; polling never changes that rate.
RAMP_POLL_SECONDS = float(os.getenv("DETECTOR_RAMP_POLL_SECONDS", "2"))
RAMP_TIMEOUT_SECONDS = float(os.getenv("DETECTOR_RAMP_TIMEOUT_SECONDS", "300"))

router = APIRouter()


class ChannelTarget(BaseModel):
    power_supply_id: int
    slot: int
    channel: int
    kind: str = "hv"
    target_value: float
    iset_value: float | None = None
    rup_value: float | None = None
    rdwn_value: float | None = None


class ChannelRef(BaseModel):
    power_supply_id: int
    slot: int
    channel: int
    kind: str = "hv"


class ApplyRequest(BaseModel):
    channels: list[ChannelTarget]
    direction: str = "to_on"


class ChannelsRequest(BaseModel):
    channels: list[ChannelRef]


def _interfaces(ids: set[int]) -> dict[int, CaenPSInterface]:
    with get_session() as session:
        rows = {
            ps.id: ps
            for ps in session.exec(select(CaenPS).where(CaenPS.id.in_(ids))).all()
        }
    missing = ids - rows.keys()
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Power supply (id={sorted(missing)}) not found",
        )
    return {
        pid: CaenPSInterface(
            SystemType(row.system_type),
            LinkType(row.link_type),
            row.arg,
            row.username,
            row.password,
        )
        for pid, row in rows.items()
    }


def _result(channel, **extra) -> dict:
    return {
        "power_supply_id": channel.power_supply_id,
        "slot": channel.slot,
        "channel": channel.channel,
        **extra,
    }


async def _apply_group(
    interfaces, group, targets, timeout, power_on: bool = True
) -> list[dict]:
    """Set every target in one group, then wait for the ramps to settle.

    Targets are assumed to be validated already. Each channel carries its own
    result; the caller decides whether to continue to the next group.
    """
    results = [_result(ch, status="pending") for ch in group]
    pending = set(range(len(group)))

    for index, channel in enumerate(group):
        iface = interfaces[channel.power_supply_id]
        target = targets[index]
        results[index]["target"] = target
        try:
            iset = getattr(channel, "iset_value", None)
            rup = getattr(channel, "rup_value", None)
            rdwn = getattr(channel, "rdwn_value", None)
            if iset is not None:
                iface.set_current_limit(channel.slot, channel.channel, iset)
            if rup is not None or rdwn is not None:
                iface.set_ramp_rates(
                    channel.slot, channel.channel, rup, rdwn
                )
            iface.set_voltage(channel.slot, channel.channel, target)
            if power_on:
                iface.power_on(channel.slot, channel.channel)
            results[index]["status"] = "ramping"
        except Exception as exc:
            results[index].update(status="error", error=str(exc))
            pending.discard(index)

    deadline = time.monotonic() + timeout
    while pending:
        for index in list(pending):
            channel = group[index]
            iface = interfaces[channel.power_supply_id]
            try:
                state = iface.read_channel_state(channel.slot, channel.channel)
            except Exception as exc:
                if is_transient_hv_error(exc):
                    continue
                results[index].update(status="error", error=str(exc))
                pending.discard(index)
                continue
            results[index].update(state)
            if is_tripped(state):
                results[index]["status"] = "tripped"
                pending.discard(index)
            elif not state["ramping"] and is_settled(
                state.get("vmon", 0), targets[index]
            ):
                results[index]["status"] = "done"
                pending.discard(index)

        if not pending:
            break
        if time.monotonic() >= deadline:
            for index in pending:
                results[index].update(
                    status="timeout",
                    error=f"still ramping after {timeout:g}s",
                )
            break
        await asyncio.sleep(RAMP_POLL_SECONDS)

    return results


def _validate_targets(interfaces, channels, targets) -> tuple[list[dict], bool]:
    """Read each channel limit and check the target before any write happens."""
    results = []
    failed = False
    for channel, target in zip(channels, targets):
        entry = _result(channel, target=target)
        try:
            vmax = interfaces[channel.power_supply_id].read_voltage_limit(
                channel.slot, channel.channel
            )
            error = validate_setpoint(target, vmax)
        except Exception as exc:
            error = str(exc)
        if error:
            entry.update(status="error", error=error)
            failed = True
        else:
            entry["status"] = "validated"
        results.append(entry)
    return results, failed


def _all_done(results: list[dict]) -> bool:
    return all(item.get("status") == "done" for item in results)


def _require_valid_kinds(channels) -> None:
    bad = sorted({ch.kind for ch in channels if ch.kind not in ("hv", "lv")})
    if bad:
        raise HTTPException(
            status_code=400,
            detail=f"kind must be 'hv' or 'lv', got {bad}",
        )


@router.post("/detector/apply")
async def apply_detector(req: ApplyRequest):
    if not req.channels:
        raise HTTPException(status_code=400, detail="No channels to apply")
    _require_valid_kinds(req.channels)

    interfaces = _interfaces({ch.power_supply_id for ch in req.channels})
    results: list[dict] = []
    try:
        targets = [ch.target_value for ch in req.channels]
        validation, failed = _validate_targets(interfaces, req.channels, targets)
        if failed:
            return {
                "success": False,
                "channels": validation,
                "error": (
                    "One or more setpoints are invalid; no channel was changed"
                ),
            }

        for kind in kind_order(req.direction):
            group = [ch for ch in req.channels if ch.kind == kind]
            if not group:
                continue
            group_results = await _apply_group(
                interfaces,
                group,
                [ch.target_value for ch in group],
                RAMP_TIMEOUT_SECONDS,
            )
            results.extend(group_results)
            if not _all_done(group_results):
                return {
                    "success": False,
                    "channels": results,
                    "error": (
                        f"{kind.upper()} channels did not reach target; "
                        "the remaining group was not applied"
                    ),
                }
        return {"success": True, "channels": results}
    finally:
        for iface in interfaces.values():
            iface.disconnect()


@router.post("/detector/off")
async def off_detector(req: ChannelsRequest):
    if not req.channels:
        raise HTTPException(status_code=400, detail="No channels to switch off")
    _require_valid_kinds(req.channels)

    interfaces = _interfaces({ch.power_supply_id for ch in req.channels})
    results: list[dict] = []
    try:
        # Power down high voltage first, then low voltage.
        for kind in kind_order("to_standby"):
            group = [ch for ch in req.channels if ch.kind == kind]
            if not group:
                continue
            group_results = await _apply_group(
                interfaces, group, [0.0 for _ in group], RAMP_TIMEOUT_SECONDS,
                power_on=False,
            )
            for channel, result in zip(group, group_results):
                try:
                    interfaces[channel.power_supply_id].power_off(
                        channel.slot, channel.channel
                    )
                    if "error" in result:
                        result["warning"] = result.pop("error")
                    result["status"] = "off"
                except Exception as exc:
                    result["status"] = "error"
                    result["error"] = f"power off failed: {exc}"
            results.extend(group_results)
        return {
            "success": all(item.get("status") == "off" for item in results),
            "channels": results,
        }
    finally:
        for iface in interfaces.values():
            iface.disconnect()


@router.post("/detector/status")
async def detector_status(req: ChannelsRequest):
    if not req.channels:
        return {"channels": []}

    interfaces = _interfaces({ch.power_supply_id for ch in req.channels})
    results = []
    try:
        for channel in req.channels:
            entry = _result(channel)
            try:
                entry.update(
                    interfaces[channel.power_supply_id].read_channel_state(
                        channel.slot, channel.channel
                    )
                )
            except Exception as exc:
                entry["error"] = str(exc)
            results.append(entry)
    finally:
        for iface in interfaces.values():
            iface.disconnect()
    return {"channels": results}


@router.post("/detector/limits")
async def detector_limits(req: ChannelsRequest):
    if not req.channels:
        return {"channels": []}

    interfaces = _interfaces({ch.power_supply_id for ch in req.channels})
    results = []
    try:
        for channel in req.channels:
            entry = _result(channel)
            iface = interfaces[channel.power_supply_id]
            try:
                entry["vmax"] = iface.read_voltage_limit(
                    channel.slot, channel.channel
                )
            except Exception as exc:
                entry["error"] = str(exc)
            results.append(entry)
    finally:
        for iface in interfaces.values():
            iface.disconnect()
    return {"channels": results}
