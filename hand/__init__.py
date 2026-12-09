"""Pi A 패키지와 이전 도구·테스트 모듈의 호환 검색 경로를 제공한다.

기존 python -m hand.<이름> 호출을 유지한다. 새 명령에는 hand.tools 또는
hand.tests 경로를 사용한다."""
from pathlib import Path

__path__.extend(str(Path(__file__).resolve().parent / name)
                for name in ("tools", "tests"))
