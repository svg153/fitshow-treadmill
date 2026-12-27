"""Async Python library for FitShow / FTMS treadmills."""

from .client import (
    CommandTimeoutError,
    NotConnectedError,
    NotRunningError,
    TreadmillClient,
    TreadmillError,
)
from .models import TreadmillState, TreadmillStatus
from .protocol import decode_frame, encode_frame

__all__ = [
    "CommandTimeoutError",
    "NotConnectedError",
    "NotRunningError",
    "TreadmillClient",
    "TreadmillError",
    "TreadmillState",
    "TreadmillStatus",
    "decode_frame",
    "encode_frame",
]

__version__ = "0.1.0"
