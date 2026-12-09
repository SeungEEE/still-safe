"""Pi A 패키지와 이전 도구·테스트 이름을 지원하는 모듈 검색 경로.

python -m hand.<이전 이름>도 동작하도록 tools와 tests를 검색한다.
새 호출에서는 hand.tools 및 hand.tests 경로를 직접 사용할 수 있다.
"""
from pathlib import Path

__path__.extend(str(Path(__file__).resolve().parent / name)
                for name in ("tools", "tests"))
