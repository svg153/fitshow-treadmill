# fitshow-treadmill

Async Python library and CLI for **FitShow / FTMS treadmills** (tested on a
Toputure TP6 with a FITSHOW `FS-BT-C1` module).

It speaks the proprietary FitShow control protocol for start / pause / stop /
target speed and reads both the FitShow workout frame and standard FTMS
Treadmill Data notifications.

> **Safety:** the treadmill must only be started with the red safety key
> inserted and a person standing next to it. The CLI refuses movement commands
> without `--yes` and caps target speed at 6 km/h unless `--allow-high-speed`
> is passed. Never automate belt start from an agent, voice assistant or
> schedule.

## Features

- Async client built on [Bleak](https://github.com/hbldh/bleak) (Windows, macOS, Linux).
- FitShow control: `start`, `pause`, `stop`, `set_speed`, status polling and
  speed-range negotiation.
- FTMS fallback (`Request Control`, target speed, start/stop, Treadmill Data).
- Normalized state model: status, speed, target speed, distance, elapsed time,
  incline, energy, heart rate, steps and speed range.
- Device quirks handled: FitShow distance in metres, FTMS Total Distance
  ignored when it stays at zero, step count estimated from distance and stride
  length when the device reports no real steps, `safety_key` blocking start.
- In-memory simulator (`SimulatedTransport`) for tests and offline demos.
- CLI with diagnostics (`scan`, `info`, `status`, `monitor --json-file`) and
  guarded control commands.

## Install

```bash
pip install git+https://github.com/svg153/fitshow-treadmill@v0.1.2
```

Or install a wheel from the [releases](https://github.com/svg153/fitshow-treadmill/releases).

## CLI

```bash
# Read-only diagnostics
fitshow-treadmill scan --timeout 10
fitshow-treadmill --address AA:BB:CC:DD:EE:FF info
fitshow-treadmill --address AA:BB:CC:DD:EE:FF status
fitshow-treadmill --address AA:BB:CC:DD:EE:FF monitor --seconds 30 --json-file walking.jsonl

# Offline demo (no Bluetooth hardware needed)
fitshow-treadmill demo

# Movement commands (require explicit confirmation)
fitshow-treadmill --address AA:BB:CC:DD:EE:FF start --yes
fitshow-treadmill --address AA:BB:CC:DD:EE:FF speed 2.0 --yes
fitshow-treadmill --address AA:BB:CC:DD:EE:FF stop
```

With `--simulate` before the subcommand, movement commands run against the
in-memory simulator instead of a real device.

## Library usage

```python
import asyncio
from fitshow_treadmill import TreadmillClient


async def main() -> None:
    client = TreadmillClient("AA:BB:CC:DD:EE:FF", stride_length_m=0.70)
    client.add_listener(lambda state: print(state.to_dict()))
    await client.connect()
    try:
        print(client.state.speed_range, client.state.status)
        await client.start()
        await asyncio.sleep(4)  # countdown, then belt moves
        await client.set_speed(2.0)  # only while running (FitShow)
        await asyncio.sleep(10)
    finally:
        await client.stop()
        await client.disconnect()


asyncio.run(main())
```

Errors: `TreadmillError` (base), `NotConnectedError`, `NotRunningError`,
`CommandTimeoutError`, `CommandRejectedError`.

## Protocol notes (observed on Toputure TP6, FITSHOW FS-BT-C1, FW V2.6.3)

- Advertises FitShow `0xFFF0` (notify `0xFFF1`, write `0xFFF2`, plus legacy
  `0xFFE0`) and FTMS `0x1826`.
- FitShow frame: `0x02 | payload | XOR(payload) | 0x03`.
- Status query `0x51`; replies for idle/safety are short, while
  running/stopped/paused include a 14-byte payload:

  | Payload byte | Field |
  |---|---|
  | 0 | `0x51` |
  | 1 | status code (`0` idle, `2` starting, `3` running, `4` stopped, `6` safety key, `10` paused) |
  | 2 | speed / 10 (km/h) |
  | 3 | incline (int8) |
  | 4..5 | elapsed seconds (LE uint16) |
  | 6..7 | distance metres (LE uint16) |
  | 8..9 | energy kcal (LE uint16) |
  | 10..11 | steps (LE uint16, reported as 0 on TP6) |
  | 12 | heart rate (0 when absent) |
  | 13 | reserved |

- Control `0x53`: `01` start (10-byte payload), `02 <speed*10> <incline>` target
  speed (only applied while running), `03` stop, `06` pause, `00` user profile.
- Info `0x50 0x02` replies with max/min speed in 0.1 km/h units (1.0–12.0 km/h
  on TP6).
- FTMS `0x2ACD`: speed, incline, elapsed, energy, heart rate; Total Distance
  stays at 0 on TP6 even while walking. Some devices send a 5-byte packet with
  flags `0x2001` carrying a 24-bit step count (bit 13); on TP6 it is always 0.
- Steps are therefore estimated as `distance / stride_length` and flagged with
  `steps_source="estimated"`.

## Prior art and credits

This is a clean-room MIT implementation written from the public FTMS
specification and from frames observed during interoperability testing. No
code is copied from GPL or unlicensed projects.

- [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift) (GPL-3.0):
  community FitShow knowledge, including status codes and the safety-key state
  (`6`); reference only, no code included.
- [dwyschka/treadmill_hacs](https://github.com/dwyschka/treadmill_hacs):
  no license; early FitShow frame observations as background only, no code used.
- [FloF317/ha-merach-treadmill](https://github.com/FloF317/ha-merach-treadmill)
  (MIT): independent FitShow HA integration; protocol cross-check.
- [mutonby/walkpad](https://github.com/mutonby/walkpad) (MIT): gamified
  dashboard for KingSmith/FTMS; inspiration for the separate dashboard, not a
  protocol source for FitShow.
- [mcdax/hass-walkingpad](https://github.com/mcdax/hass-walkingpad) (MIT):
  WalkingPad HA integration (FTMS/WiLink/Sperax); architecture reference.
- [dudanov/hassio-ftms](https://github.com/dudanov/hassio-ftms) (Apache-2.0):
  generic FTMS HA integration; FTMS standard reference.
- [ph4r05/ph4-walkingpad](https://github.com/ph4r05/ph4-walkingpad) (MIT):
  related KingSmith WiLink controller; different protocol. Idea for the CLI
  JSON state log (`monitor --json-file`) is credited to its `--json-file`
  recording option; implementation is original.

## Development

```bash
python -m venv .venv
. .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
ruff check .
pytest
```

The simulator exercises the full client state machine without Bluetooth
hardware; protocol tests use real captured frames.

## License

MIT — see [LICENSE](LICENSE).

[![CI](https://github.com/svg153/fitshow-treadmill/actions/workflows/ci.yml/badge.svg)](https://github.com/svg153/fitshow-treadmill/actions/workflows/ci.yml)

## Architecture

```mermaid
flowchart LR
  C[CLI / library users] --> F[fitshow-treadmill]
  F -->|BLE/FTMS| T[TP6 treadmill]
```
