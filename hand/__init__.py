"""Pi A runtime package with compatibility for earlier tool/test module names.

Keep ``python -m hand.<old_name>`` working without importing hardware or tests.
New commands should use hand.tools and hand.tests explicitly.
"""
from pathlib import Path

__path__.extend(str(Path(__file__).resolve().parent / name)
                for name in ("tools", "tests"))
