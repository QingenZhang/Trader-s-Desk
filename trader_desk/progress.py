"""Progress lines for long jobs, so a slow run can be told apart from a stuck one.

The CLI prints these to stderr with a timestamp. Library code just logs to
the `desk.progress` logger; tests and the dashboard stay quiet.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("desk.progress")


_debug = False


def set_debug(on: bool) -> None:
    global _debug
    _debug = on


def debug_enabled() -> bool:
    return _debug


def say(message: str, *args) -> None:
    log.info(message, *args)


def enable(stream=sys.stderr) -> None:
    if any(getattr(h, "_desk", False) for h in log.handlers):
        return
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    handler._desk = True
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
