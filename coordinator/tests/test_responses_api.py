"""Responses API 文字擷取與 wire 選擇。"""

from __future__ import annotations

from app.providers.responses_api import _extract_output_text


def test_extract_output_text_helper():
    assert _extract_output_text({"output_text": "你好"}) == "你好"
    data = {
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": "走一走"}],
            }
        ]
    }
    assert _extract_output_text(data) == "走一走"
