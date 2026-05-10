"""AIProvider：默认使用 OpenAI 客户端桩（无需 DEEPSEEK_API_KEY、不外网）。"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


def test_generate_report_openai_stub(monkeypatch):
    """验证 generate_report 拼装请求并解析返回文本（不调用真实 DeepSeek）。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "stub-key-for-unit-test")
    from app.config import get_settings

    get_settings.cache_clear()

    from app.services import ai_provider as ap

    class FakeMessage:
        content = (
            "简述 ```json\n"
            '{"signal":"持有","confidence":0.5,"composite_score":50}\n'
            "``` END_OF_REPORT"
        )

    class FakeChoice:
        message = FakeMessage()

    class FakeResp:
        choices = [FakeChoice()]

    class FakeCompletions:
        def create(self, **kwargs):
            return FakeResp()

    class FakeChat:
        def __init__(self) -> None:
            self.completions = FakeCompletions()

    class FakeClient:
        def __init__(self, **kwargs):
            self.chat = FakeChat()

    monkeypatch.setattr(ap, "OpenAI", FakeClient)

    from app.services.ai_provider import AIProvider

    p = AIProvider()
    snap = {
        "stock_code": "000001",
        "stock_name": "测试",
        "cutoff": "2026-01-01",
        "technical": {"latest_close": 10.0},
    }
    text = p.generate_report(
        "请输出 JSON 与 END_OF_REPORT",
        snap,
        model_name="deepseek-chat",
        temperature=0.1,
        top_p=1.0,
        max_tokens=256,
        web_search=False,
        deep_think=False,
    )
    assert len(text) > 20
    assert "END_OF_REPORT" in text or "json" in text.lower()

    get_settings.cache_clear()
