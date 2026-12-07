"""Compatibility entry point for the tape runner now kept in hand.legacy."""
import sys

from hand.legacy import imx500_tape_integrated_320 as _runner

if __name__ == "__main__":
    _runner.main(retain_locked_zones=_runner.parse_args().retain_locked_zones)
else:
    sys.modules[__name__] = _runner
