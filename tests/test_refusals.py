"""Refusal messages reach users word for word, so they state the problem only."""
import re
from pathlib import Path


def test_no_refusal_message_tells_the_reader_to_call_a_tool():
    """Refusal messages reach users word for word, so they state the problem only."""
    source = (Path(__file__).parent.parent / "app" / "service.py").read_text(encoding="utf-8")
    messages = re.findall(r'Refused\("\w+", f?"([^"]*)"', source)
    assert messages and not [m for m in messages if re.search(r"\b(call|preview_order|place_order)\b", m, re.I)]
