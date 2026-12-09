"""이전 테이프 실행 및 import 경로를 hand.legacy의 구현에 연결한다."""
import sys

from hand.legacy import imx500_tape_integrated_320 as _runner

if __name__ == "__main__":
    _runner.main(retain_locked_zones=_runner.parse_args().retain_locked_zones)
else:
    sys.modules[__name__] = _runner
