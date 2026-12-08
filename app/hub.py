"""Device registry, live state store and command lifecycle.

The interesting part is the command lifecycle. A dashboard that flips a toggle
and assumes success lies to the operator whenever the mesh drops a packet, so
every write goes through pending -> confirmed | failed, where "confirmed" means
the device itself echoed the new value back.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import math
import time
from typing import Any

from app.adapters.base import DeviceAdapter
from app.groups import GroupStore
from app.labels import LabelStore
from app.models import (
    CHOICES,
    CONFIRM_TOLERANCE,
    TARGET_TEMPERATURE_RANGE,
    WRITABLE,
    Capability,
    Command,
    CommandError,
    Device,
    StateEvent,
)

log = logging.getLogger(__name__)

#: Dropped by the broadcaster when a subscriber stops draining its queue.
QUEUE_LIMIT = 256

#: How long to gather adapter "something changed" calls before re-reading the
#: device list. Long enough to collapse a bridge-sized burst, short enough that
#: a light going offline is visible about as fast as a human notices.
RESYNC_DELAY = 0.3

#: Gap between the commands of a group switch. A room full of lamps sent in
#: one burst is how a Zigbee mesh starts dropping packets.
BULK_GAP = 0.15

#: How long a command that timed out may still be confirmed by a late echo.
#: A cloud round trip can outlast any sensible timeout now and then; when the
#: device does report the value after all, the operator should hear that it
#: worked rather than be left with "failed" for something that happened.
LATE_ECHO_SECONDS = 120.0


class _Pending:
    __slots__ = ("target", "started", "task")

    def __init__(self, target: Any, started: float, task: asyncio.Task | None = None):
        self.target = target
        self.started = started
        self.task = task


class Hub:
    def __init__(
        self,
        adapter: DeviceAdapter,
        command_timeout: float = 5.0,
        recorder: Any | None = None,
        labels: LabelStore | None = None,
        groups: GroupStore | None = None,
    ) -> None:
        self._adapter = adapter
        self._timeout = command_timeout
        self._recorder = recorder
        self._labels = labels or LabelStore(None)
        self._groups = groups or GroupStore(None)
        # Group switches still sending, with the devices each will touch.
        self._bulk: dict[asyncio.Task, frozenset[str]] = {}
        # Called with (event, previous) on every state report: automations.
        self._listeners: list[Any] = []
        self._devices: dict[str, Device] = {}
        self._states: dict[tuple[str, Capability], StateEvent] = {}
        self._pending: dict[tuple[str, Capability], _Pending] = {}
        # Timed-out commands still open to a late echo: target, when it was
        # sent, and until when an echo still counts.
        self._late: dict[tuple[str, Capability], tuple[Any, float, float]] = {}
        self._subscribers: set[asyncio.Queue[dict]] = set()
        self._adapter_connected = False
        self._lock = asyncio.Lock()
        self._resync: asyncio.Task | None = None

    # ------------------------------------------------------------------ life

    async def start(self) -> None:
        self._adapter.on_devices_changed = self._devices_changed
        await self._adapter.start(self._on_state, self._on_status)
        await self.refresh()

    async def stop(self) -> None:
        for pending in self._pending.values():
            if pending.task:
                pending.task.cancel()
        self._pending.clear()
        self._late.clear()
        for task in [self._resync, *self._bulk]:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._resync = None
        self._bulk.clear()
        await self._adapter.stop()

    async def refresh(self) -> None:
        """Re-read the device list from the adapter and publish it."""
        devices = await self._adapter.discover()
        async with self._lock:
            self._devices = {d.id: d for d in devices}
        if self._recorder is not None:
            # The inventory table should read like the dashboard does, so the
            # local names go in -- but on copies: the adapter owns these
            # objects and mutates `online` on them.
            await self._recorder.sync_devices([self._renamed(d) for d in devices])
        await self._broadcast(self.snapshot())

    async def _devices_changed(self) -> None:
        """An adapter says the inventory moved -- a device appeared, vanished,
        or went offline.

        Coalesced, because these arrive in bursts: a bridge losing power takes
        every one of its devices with it, and each would otherwise be its own
        re-discover and its own broadcast to every open dashboard.
        """
        if self._resync is not None and not self._resync.done():
            return
        self._resync = asyncio.create_task(self._resync_soon())

    async def _resync_soon(self) -> None:
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(RESYNC_DELAY)
            try:
                await self.refresh()
            except Exception as exc:  # noqa: BLE001 - a stale list beats a crash
                log.warning("could not resync devices: %s", exc)

    def _renamed(self, device: Device) -> Device:
        entry = self._labels.get(device.id)
        if not entry:
            return device
        return dataclasses.replace(
            device, name=entry.get("name", device.name), room=entry.get("room", device.room)
        )

    async def relabel(self, device_id: str, name: Any = None, room: Any = None) -> dict[str, Any]:
        """Rename a device locally. Matter only ever offers the hub's own label,
        which is usually not the name the operator gave it."""
        if device_id not in self._devices:
            raise LookupError("unknown device " + repr(device_id))
        self._labels.set(device_id, name=name, room=room)
        device = self._describe(self._devices[device_id])
        await self._broadcast(
            {"type": "devices", "devices": [self._describe(d) for d in self._devices.values()]}
        )
        return device

    # ------------------------------------------------- for automations

    def add_listener(self, listener: Any) -> None:
        """Have `listener(event, previous)` called on every state report. It
        runs inline, so it must be quick and must not block."""
        self._listeners.append(listener)

    async def publish(self, message: dict[str, Any]) -> None:
        """Send a message to every open dashboard."""
        await self._broadcast(message)

    def state_value(self, device_id: str, capability: str) -> Any:
        try:
            state = self._states.get((device_id, Capability(capability)))
        except ValueError:
            return None
        return state.value if state is not None else None

    def described(self) -> list[dict[str, Any]]:
        """Devices as the dashboard sees them: local names and rooms applied."""
        return [self._describe(d) for d in self._devices.values()]

    # ---------------------------------------------------------------- groups

    @property
    def groups(self) -> GroupStore:
        return self._groups

    async def groups_changed(self) -> None:
        """Tell every open dashboard the group list moved."""
        await self._broadcast({"type": "groups", "groups": self._groups.list()})

    def switch_many(self, device_ids: list[str], on: bool) -> list[str]:
        """Switch a set of devices on or off, one command at a time.

        Returns at once with the ids that will be sent; the commands go out
        from a background task, BULK_GAP apart, and each reports through the
        usual pending -> confirmed | failed messages. One request from the
        browser instead of one per device, and the run finishes even if the
        phone that started it is put away. A newer switch cancels an older
        one still running only where they share devices -- "all on" then "all
        off" should end off -- and leaves an unrelated group to finish.
        """
        targets = []
        for device_id in dict.fromkeys(device_ids):
            device = self._devices.get(device_id)
            if device is None or not device.online or Capability.SWITCH not in device.capabilities:
                continue
            state = self._states.get((device_id, Capability.SWITCH))
            if state is not None and state.value == on and (device_id, Capability.SWITCH) not in self._pending:
                continue   # already there
            targets.append(device_id)

        touched = frozenset(device_ids)
        for task, devices in list(self._bulk.items()):
            if devices & touched:
                task.cancel()
        if targets:
            task = asyncio.create_task(self._switch_in_turn(targets, on))
            self._bulk[task] = touched
            task.add_done_callback(lambda t: self._bulk.pop(t, None))
        return targets

    async def _switch_in_turn(self, device_ids: list[str], on: bool) -> None:
        with contextlib.suppress(asyncio.CancelledError):
            for i, device_id in enumerate(device_ids):
                if i:
                    await asyncio.sleep(BULK_GAP)
                try:
                    await self.execute(device_id, Capability.SWITCH.value, on)
                except (LookupError, ValueError, CommandError) as exc:
                    # execute() has already told the dashboards about a
                    # failed command; the rest of the group still goes.
                    log.info("group switch skipped %s: %s", device_id, exc)

    def seed_states(self, events: list[StateEvent]) -> None:
        """Pre-load cached readings (from the DB) so the dashboard is populated
        before the first live report arrives. Never overwrites live data."""
        for event in events:
            self._states.setdefault((event.device_id, event.capability), event)

    # ------------------------------------------------------------- read side

    @property
    def devices(self) -> list[Device]:
        return list(self._devices.values())

    @property
    def adapter(self) -> DeviceAdapter:
        return self._adapter

    def _describe(self, device: Device) -> dict[str, Any]:
        return self._labels.apply(device.to_dict())

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "adapter": self._adapter.name,
            "connected": self._adapter_connected,
            "devices": [self._describe(d) for d in self._devices.values()],
            "groups": self._groups.list(),
            "states": [s.to_dict() for s in self._states.values()],
            "pending": [
                {"device_id": did, "capability": cap.value, "value": p.target}
                for (did, cap), p in self._pending.items()
            ],
        }

    def subscribe(self) -> asyncio.Queue[dict]:
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        self._subscribers.discard(queue)

    # ------------------------------------------------------------ write side

    async def execute(self, device_id: str, capability: str, value: Any) -> dict[str, Any]:
        device = self._devices.get(device_id)
        if device is None:
            raise LookupError("unknown device " + repr(device_id))
        try:
            cap = Capability(capability)
        except ValueError as exc:
            raise LookupError("unknown capability " + repr(capability)) from exc
        if cap not in device.capabilities or cap not in WRITABLE:
            raise LookupError(device_id + " does not accept writes to " + capability)

        value = _coerce(cap, value)
        allowed = device.choices.get(cap)
        if allowed and value not in allowed:
            raise ValueError(
                "%s does not support %s %r (it takes %s)"
                % (device.name, cap.value, value, ", ".join(allowed))
            )
        key = (device_id, cap)

        # A newer command supersedes whatever was still in flight for this key.
        previous = self._pending.pop(key, None)
        if previous and previous.task:
            previous.task.cancel()
        self._late.pop(key, None)

        pending = _Pending(target=value, started=time.time())
        self._pending[key] = pending
        await self._broadcast(
            {
                "type": "command",
                "status": "pending",
                "device_id": device_id,
                "capability": cap.value,
                "value": value,
            }
        )

        try:
            await self._adapter.execute(Command(device_id, cap, value))
        except CommandError as exc:
            self._pending.pop(key, None)
            await self._broadcast(
                {
                    "type": "command",
                    "status": "failed",
                    "device_id": device_id,
                    "capability": cap.value,
                    "value": value,
                    "reason": str(exc),
                }
            )
            raise

        pending.task = asyncio.create_task(
            self._expire(key, value, self._confirm_timeout(device_id))
        )
        return {
            "status": "pending",
            "device_id": device_id,
            "capability": cap.value,
            "value": value,
        }

    def _confirm_timeout(self, device_id: str) -> float:
        """How long to wait for this device's echo.

        COMMAND_TIMEOUT suits Matter, where the echo comes back over the LAN
        in well under a second. A cloud backend can declare that it needs
        longer (`confirm_timeout`): Toshiba's goes phone -> cloud -> AC ->
        cloud -> here, and regularly takes more than 5 seconds.
        """
        adapter: Any = self._adapter
        route = getattr(adapter, "route", None)
        if route is not None:
            with contextlib.suppress(CommandError):
                adapter = route(device_id)
        return max(self._timeout, getattr(adapter, "confirm_timeout", None) or 0.0)

    async def _expire(self, key: tuple[str, Capability], value: Any, timeout: float) -> None:
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(timeout)
            pending = self._pending.pop(key, None)
            if pending is None:
                return
            device_id, cap = key
            # No echo, yet the device already reports the value asked for:
            # the command was for what it was already doing. A device only
            # reports a change, so this is the one case where silence is right
            # -- e.g. 25 -> 26 -> 25 tapped faster than the AC applied the 26.
            current = self._states.get(key)
            if current is not None and _matches(cap, value, current.value):
                await self._confirm(device_id, cap, current.value, pending.started)
                return
            log.warning("command timed out: %s %s -> %r", device_id, cap.value, value)
            self._late[key] = (value, pending.started, time.time() + LATE_ECHO_SECONDS)
            await self._broadcast(
                {
                    "type": "command",
                    "status": "failed",
                    "device_id": device_id,
                    "capability": cap.value,
                    "value": value,
                    "reason": "no state echo within %gs" % timeout,
                }
            )

    async def _confirm(
        self, device_id: str, cap: Capability, value: Any, started: float, late: bool = False
    ) -> None:
        message = {
            "type": "command",
            "status": "confirmed",
            "device_id": device_id,
            "capability": cap.value,
            "value": value,
            "latency_ms": round((time.time() - started) * 1000),
        }
        if late:
            message["late"] = True
        await self._broadcast(message)

    # ----------------------------------------------------- adapter callbacks

    async def _on_state(self, event: StateEvent) -> None:
        key = (event.device_id, event.capability)
        previous = self._states.get(key)
        self._states[key] = event

        for listener in self._listeners:
            try:
                listener(event, previous)
            except Exception as exc:  # noqa: BLE001 - a bad rule must not stop the house
                log.warning("state listener failed: %s", exc)

        if self._recorder is not None:
            await self._recorder.record(event)

        pending = self._pending.get(key)
        if pending is not None and _matches(event.capability, pending.target, event.value):
            self._pending.pop(key, None)
            if pending.task:
                pending.task.cancel()
            await self._confirm(event.device_id, event.capability, event.value, pending.started)
        elif pending is None and key in self._late:
            target, started, until = self._late[key]
            if time.time() > until:
                del self._late[key]
            elif _matches(event.capability, target, event.value):
                # Reported "failed" already; it worked after all. Say so.
                del self._late[key]
                log.info("late echo: %s %s -> %r", event.device_id, event.capability.value, event.value)
                await self._confirm(event.device_id, event.capability, event.value, started, late=True)

        # Suppress duplicate telemetry so idle sensors do not spam every client.
        if previous is not None and previous.value == event.value and pending is None:
            return
        await self._broadcast({"type": "state", **event.to_dict()})

    async def _on_status(self, connected: bool) -> None:
        if connected == self._adapter_connected:
            return
        self._adapter_connected = connected
        await self._broadcast(
            {"type": "adapter", "connected": connected, "adapter": self._adapter.name}
        )
        if connected:
            await self.refresh()

    # --------------------------------------------------------------- fan-out

    async def _broadcast(self, message: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                # Slow client: drop it rather than let it stall the event loop.
                log.warning("dropping slow websocket subscriber")
                self._subscribers.discard(queue)


def _coerce(cap: Capability, value: Any) -> Any:
    """The value the device should get, or ValueError when there is none.

    Request bodies are parsed by Python's json, which accepts NaN and Infinity;
    int(round()) of those, or float() of a word, would otherwise escape as a
    500 instead of telling the caller what was wrong.
    """
    if cap is Capability.SWITCH:
        if isinstance(value, str):
            return value.lower() in {"1", "true", "on", "yes"}
        return bool(value)
    if cap is Capability.BRIGHTNESS:
        return max(0, min(100, _whole(cap, value)))
    if cap is Capability.COLOR_TEMP:
        return max(1700, min(6500, _whole(cap, value)))
    if cap is Capability.TARGET_TEMPERATURE:
        low, high = TARGET_TEMPERATURE_RANGE
        return max(low, min(high, _whole(cap, value)))
    if cap in CHOICES:
        if not isinstance(value, str) or value.lower() not in CHOICES[cap]:
            raise ValueError("%s must be one of %s" % (cap.value, ", ".join(CHOICES[cap])))
        return value.lower()
    return value


def _whole(cap: Capability, value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s needs a number, not %r" % (cap.value, value)) from None
    if not math.isfinite(number):
        raise ValueError("%s needs a finite number, not %r" % (cap.value, value))
    return int(round(number))


def _matches(cap: Capability, target: Any, actual: Any) -> bool:
    tolerance = CONFIRM_TOLERANCE.get(cap)
    if tolerance is None:
        return target == actual
    try:
        return abs(float(target) - float(actual)) <= tolerance
    except (TypeError, ValueError):
        return target == actual
