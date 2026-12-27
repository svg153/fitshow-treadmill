"""Protocol tests using frames captured from a real FitShow/FTMS treadmill."""

from __future__ import annotations

import pytest

from fitshow_treadmill.models import TreadmillStatus
from fitshow_treadmill.protocol import (
    decode_frame,
    encode_frame,
    ftms_feature_supports_step_count,
    parse_ack,
    parse_control_point_response,
    parse_ftms_status,
    parse_speed_range,
    parse_status_payload,
    parse_treadmill_data,
    pause_payload,
    speed_range_query_payload,
    start_payload,
    status_query_payload,
    stop_payload,
    target_speed_payload,
    user_profile_payload,
)


def test_frame_roundtrip_and_checksum() -> None:
    frame = encode_frame(bytes((0x51, 0x00)))
    assert frame == bytes.fromhex("0251005103")
    assert decode_frame(frame) == b"\x51\x00"
    assert encode_frame(bytes((0x53, 0x03))) == bytes.fromhex("0253035003")
    assert decode_frame(bytes.fromhex("0251035003")) is None  # bad XOR
    assert decode_frame(bytes.fromhex("020003")) is None  # too short
    assert decode_frame(bytes.fromhex("0351005103")) is None  # bad header
    assert decode_frame(bytes.fromhex("0251005104")) is None  # bad footer


def test_speed_range_reply() -> None:
    payload = decode_frame(bytes.fromhex("025002780a2003"))
    assert payload == bytes.fromhex("5002780a")
    assert parse_speed_range(payload) == (1.0, 12.0)
    assert parse_speed_range(b"\x50\x02") is None


def test_running_status_frame() -> None:
    payload = decode_frame(bytes.fromhex("025103140012000a000000000000005e03"))
    assert payload is not None
    parsed = parse_status_payload(payload)
    assert parsed["code"] == 3
    assert parsed["status"] == TreadmillStatus.RUNNING
    assert parsed["speed_kmh"] == 2.0
    assert parsed["elapsed_s"] == 18
    assert parsed["distance_m"] == 10.0
    assert parsed["energy_kcal"] == 0
    assert parsed["steps"] == 0
    assert parsed["heart_rate"] == 0


def test_stopped_status_frame() -> None:
    payload = decode_frame(bytes.fromhex("025104120015000a000000000000005803"))
    assert payload is not None
    parsed = parse_status_payload(payload)
    assert parsed["status"] == TreadmillStatus.STOPPED
    assert parsed["speed_kmh"] == 1.8
    assert parsed["elapsed_s"] == 21
    assert parsed["distance_m"] == 10.0


def test_short_idle_and_safety_key_frames() -> None:
    idle = parse_status_payload(b"\x51\x00")
    assert idle == {"code": 0, "status": TreadmillStatus.IDLE}
    safety = parse_status_payload(b"\x51\x06\x00")
    assert safety["status"] == TreadmillStatus.SAFETY_KEY
    assert "speed_kmh" not in safety
    with pytest.raises(ValueError):
        parse_status_payload(b"\x50\x02")


def test_acks_and_builders() -> None:
    assert parse_ack(decode_frame(bytes.fromhex("025301035103")) or b"") == (0x53, 0x01)
    assert parse_ack(decode_frame(bytes.fromhex("025302144503")) or b"") == (0x53, 0x02)
    assert parse_ack(decode_frame(bytes.fromhex("0253035003")) or b"") == (0x53, 0x03)
    assert start_payload() == bytes((0x53, 0x01, 0, 0, 0, 0, 0, 0, 0, 0))
    assert stop_payload() == bytes((0x53, 0x03))
    assert pause_payload() == bytes((0x53, 0x06))
    assert target_speed_payload(2.0) == bytes((0x53, 0x02, 20, 0))
    assert target_speed_payload(99.0)[2] == 255
    assert status_query_payload() == bytes((0x51,))
    assert speed_range_query_payload() == bytes((0x50, 0x02))
    profile = user_profile_payload(80.0)
    assert profile[0:2] == bytes((0x53, 0x00))
    assert profile[6] == 80


def test_ftms_treadmill_data() -> None:
    captured = bytes.fromhex("8c050000000000000000000000ffffff000000")
    parsed = parse_treadmill_data(captured)
    assert parsed["speed_kmh"] == 0.0
    assert parsed["distance_m"] == 0.0
    assert parsed["incline_pct"] == 0.0
    assert parsed["energy_kcal"] == 0
    assert parsed["heart_rate"] == 0
    assert parsed["elapsed_s"] == 0


def test_ftms_step_extension_packet() -> None:
    assert parse_treadmill_data(bytes.fromhex("0120000000")) == {"steps": 0}
    assert parse_treadmill_data(bytes.fromhex("0120e80300")) == {"steps": 1000}
    assert parse_treadmill_data(b"\x01") == {}
    # truncated frames must be discarded, never raise IndexError/struct.error
    assert parse_treadmill_data(bytes.fromhex("0400")) == {}
    assert parse_treadmill_data(bytes.fromhex("0c00")) == {}


def test_ftms_status_and_control_point() -> None:
    assert parse_ftms_status(bytes((0x01,))) == TreadmillStatus.IDLE
    assert parse_ftms_status(bytes((0x04,))) == TreadmillStatus.RUNNING
    assert parse_ftms_status(bytes((0x02, 0x02))) == TreadmillStatus.PAUSED
    assert parse_ftms_status(bytes((0x02, 0x01))) == TreadmillStatus.STOPPED
    assert parse_ftms_status(b"") is None
    assert parse_control_point_response(bytes.fromhex("800001")) == (0x00, 0x01)
    assert parse_control_point_response(bytes.fromhex("800005")) == (0x00, 0x05)
    assert parse_control_point_response(b"\x00") is None


def test_ftms_feature_steps_bit() -> None:
    assert ftms_feature_supports_step_count(bytes.fromhex("c45600000f000000"))
    assert not ftms_feature_supports_step_count(bytes.fromhex("00000000"))
    assert not ftms_feature_supports_step_count(b"\x00")
