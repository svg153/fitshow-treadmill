"""Command-line interface for FitShow/FTMS treadmills."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
import time
from typing import Any

from .client import TreadmillClient
from .const import DEFAULT_SPEED_RANGE, FITSHOW_SERVICES, FTMS_SERVICE
from .simulator import SimulatedTransport

CLI_MAX_SPEED_KMH = 6.0


def _print_state(state: dict[str, Any] | Any) -> None:
    data = state.to_dict() if hasattr(state, "to_dict") else state
    keys = (
        "status",
        "speed_kmh",
        "target_speed_kmh",
        "distance_m",
        "elapsed_s",
        "steps",
        "steps_source",
        "energy_kcal",
        "heart_rate",
        "incline_pct",
    )
    parts = [f"{key}={data.get(key)}" for key in keys if data.get(key) not in (None, "")]
    print("  ".join(parts), flush=True)


async def _scan(args: argparse.Namespace) -> int:
    from bleak import BleakScanner

    discovered = await BleakScanner.discover(timeout=args.timeout, return_adv=True)
    rows = []
    for address, (device, adv) in discovered.items():
        name = adv.local_name or device.name or "(unnamed)"
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        supported = FTMS_SERVICE in uuids or any(s in uuids for s in FITSHOW_SERVICES)
        rows.append((adv.rssi if adv.rssi is not None else -999, address, name, uuids, supported))
    for rssi, address, name, uuids, supported in sorted(rows, reverse=True):
        marker = "*" if supported else " "
        print(f"{marker} {address}  rssi={rssi}  name={name!r}  services={','.join(uuids)}")
    print("\n* = advertises FTMS (0x1826) or FitShow (0xFFF0/0xFFE0)")
    return 0


async def _info(args: argparse.Namespace) -> int:
    from bleak import BleakClient

    async with BleakClient(args.address, timeout=20) as client:
        print("connected:", client.is_connected)
        for service in client.services:
            print(f"\n[SERVICE] {service.uuid}  {service.description}")
            for char in service.characteristics:
                print(f"  [CHAR] {char.uuid}  props={char.properties}")
                if "read" in char.properties:
                    with contextlib.suppress(Exception):
                        value = await asyncio.wait_for(client.read_gatt_char(char), 3.0)
                        printable = value.decode("utf-8", "replace") if value else ""
                        print(f"         value={value.hex()} ({printable!r})")
    return 0


async def _monitor(args: argparse.Namespace) -> int:
    transport = SimulatedTransport() if args.simulate else None
    client = TreadmillClient(
        None if args.simulate else args.address,
        weight_kg=args.weight,
        stride_length_m=args.stride,
        transport=transport,
        poll_interval=0.02 if args.simulate else 1.0,
    )
    last: dict[str, Any] = {}

    with contextlib.ExitStack() as stack:
        sink = (
            stack.enter_context(open(args.json_file, "a", encoding="utf-8"))
            if args.json_file
            else None
        )

        def on_state(state: Any) -> None:
            data = state.to_dict()
            if sink is not None:
                sink.write(json.dumps({"ts": time.time(), **data}) + "\n")
                sink.flush()
            changed = {k: v for k, v in data.items() if last.get(k) != v}
            if changed:
                last.update(changed)
                _print_state(data)

        client.add_listener(on_state)
        try:
            await client.connect()
            if args.simulate:
                await asyncio.sleep(0.05)
                await client.start()
                await asyncio.sleep(0.1)
                await client.set_speed(2.0)
                await asyncio.sleep(0.15)
                await client.stop()
                await asyncio.sleep(0.15)
                return 0
            try:
                if args.seconds:
                    await asyncio.sleep(args.seconds)
                else:
                    while True:
                        await asyncio.sleep(1)
            except (KeyboardInterrupt, asyncio.CancelledError):
                pass
        finally:
            await client.disconnect()
    return 0


async def _status(args: argparse.Namespace) -> int:
    transport = SimulatedTransport() if args.simulate else None
    client = TreadmillClient(
        None if args.simulate else args.address,
        weight_kg=args.weight,
        stride_length_m=args.stride,
        transport=transport,
    )
    await client.connect()
    try:
        if args.simulate:
            for _ in range(3):
                await asyncio.sleep(0.05)
        else:
            await asyncio.sleep(args.settle)
        print(json.dumps(client.state.to_dict(), indent=2))
    finally:
        await client.disconnect()
    return 0


async def _control(args: argparse.Namespace) -> int:
    if args.command in ("start", "speed") and not args.yes:
        print(
            "Refusing to move the belt without --yes. Check that the safety key is in "
            "place and that someone is standing next to the treadmill.",
            file=sys.stderr,
        )
        return 2
    transport = SimulatedTransport() if args.simulate else None
    client = TreadmillClient(
        None if args.simulate else args.address,
        weight_kg=args.weight,
        stride_length_m=args.stride,
        transport=transport,
    )
    await client.connect()
    try:
        if args.simulate:
            await asyncio.sleep(0.05)
        if args.command == "start":
            await client.start()
            print("start acknowledged")
        elif args.command == "stop":
            await client.stop()
            print("stop acknowledged")
        elif args.command == "pause":
            await client.pause()
            print("pause acknowledged")
        elif args.command == "speed":
            speed = args.speed
            if not args.allow_high_speed and speed > CLI_MAX_SPEED_KMH:
                print(
                    f"Warning: limiting speed to {CLI_MAX_SPEED_KMH} km/h "
                    "(use --allow-high-speed to override)",
                    file=sys.stderr,
                )
                speed = CLI_MAX_SPEED_KMH
            await client.set_speed(speed)
            print(f"target speed set to {client.state.target_speed_kmh} km/h")
        if args.simulate:
            await asyncio.sleep(0.1)
        else:
            await asyncio.sleep(args.settle)
        _print_state(client.state)
    finally:
        await client.disconnect()
    return 0


async def _demo(_args: argparse.Namespace) -> int:
    transport = SimulatedTransport(time_step=5.0)
    client = TreadmillClient(
        transport=transport,
        poll_interval=0.02,
        command_timeout=1.0,
        stride_length_m=0.70,
    )

    def on_state(state: Any) -> None:
        _print_state(state)

    client.add_listener(on_state)
    await client.connect()
    print(f"speed range: {client.state.speed_range or DEFAULT_SPEED_RANGE}")
    print("-- start")
    await client.start()
    await asyncio.sleep(0.15)
    print("-- target 2.0 km/h")
    await client.set_speed(2.0)
    await asyncio.sleep(0.2)
    print("-- stop")
    await client.stop()
    await asyncio.sleep(0.15)
    await client.disconnect()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fitshow-treadmill",
        description="FitShow/FTMS treadmill diagnostics and control",
    )
    parser.add_argument("--address", help="Bluetooth address or device UUID")
    parser.add_argument("--weight", type=float, default=75.0, help="user weight in kg")
    parser.add_argument("--stride", type=float, default=0.70, help="stride length in m")
    parser.add_argument("--simulate", action="store_true", help="use the built-in simulator")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="scan for BLE devices")
    p_scan.add_argument("--timeout", type=float, default=10.0)
    p_scan.set_defaults(func=_scan)

    p_info = sub.add_parser("info", help="show GATT services and readable values")
    p_info.set_defaults(func=_info)

    p_monitor = sub.add_parser("monitor", help="connect and stream state changes")
    p_monitor.add_argument("--seconds", type=float, default=0.0)
    p_monitor.add_argument(
        "--json-file",
        help="append one JSON line per state update (timestamped diagnostic log)",
    )
    p_monitor.set_defaults(func=_monitor)

    p_status = sub.add_parser("status", help="print the current state as JSON")
    p_status.add_argument("--settle", type=float, default=1.5)
    p_status.set_defaults(func=_status)

    for name in ("start", "stop", "pause"):
        p = sub.add_parser(name, help=f"send {name} to the treadmill")
        p.add_argument("--yes", action="store_true", help="confirm movement commands")
        p.add_argument("--settle", type=float, default=1.5)
        p.set_defaults(func=_control)

    p_speed = sub.add_parser("speed", help="set target speed in km/h (belt must be running)")
    p_speed.add_argument("speed", type=float)
    p_speed.add_argument("--yes", action="store_true", help="confirm movement commands")
    p_speed.add_argument("--allow-high-speed", action="store_true")
    p_speed.add_argument("--settle", type=float, default=1.5)
    p_speed.set_defaults(func=_control)

    p_demo = sub.add_parser("demo", help="offline simulator demonstration")
    p_demo.set_defaults(func=_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if (
        args.command in ("info", "monitor", "status", "start", "stop", "pause", "speed")
        and not args.address
        and not args.simulate
    ):
        parser.error("--address is required (or use --simulate)")
    started = time.monotonic()
    try:
        rc = asyncio.run(args.func(args))
    except KeyboardInterrupt:
        rc = 130
    elapsed = time.monotonic() - started
    if rc:
        print(f"exit {rc} after {elapsed:.1f}s", file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
