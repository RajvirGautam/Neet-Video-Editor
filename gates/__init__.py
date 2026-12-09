"""Gates: every finished video is measured before it can reach To review, be passed, or go to YouTube.

    from gates import run_flow, verify
    report = run_flow("pyq", "part2.mp4", kind="pyq", presenter="ritesh", part=2, parts=2)
    report["ok"]          # False if any gate failed
    verify("part2.mp4", "pyq")   # the passing report for THIS file's bytes, or None

The flows are config/gates/<flow>.json; the rules the engine keeps are in docs/GATES.md.
"""
from .core import (GateError, compact, describe, failures_text, flows, load_flow, needs_shaping, run_flow, verify,
                   verify_or_raise)

__all__ = ["GateError", "run_flow", "verify", "verify_or_raise", "load_flow", "flows", "compact", "describe",
           "failures_text", "needs_shaping"]
