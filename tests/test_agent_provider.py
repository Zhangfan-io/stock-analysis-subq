"""批量分析引擎通道：OpenCode CLI provider 与工厂切换（全部离线，mock 子进程）。"""
from __future__ import annotations

import json
import sys

import pytest

from app.services import agent_provider as ap
from app.services.ai_provider import AIProvider, SKIP_AI_STUB_REPORT


def test_provider_name_and_factory(monkeypatch):
    monkeypatch.delenv("ANALYSIS_PROVIDER", raising=False)
    assert ap.provider_name() == "opencode"
    assert isinstance(ap.create_analysis_provider(), ap.OpenCodeProvider)

    monkeypatch.setenv("ANALYSIS_PROVIDER", "deepseek")
    assert ap.provider_name() == "deepseek"
    assert isinstance(ap.create_analysis_provider(), AIProvider)

    monkeypatch.setenv("ANALYSIS_PROVIDER", "claude")
    with pytest.raises(ValueError, match="不支持的 ANALYSIS_PROVIDER"):
        ap.create_analysis_provider()


def test_find_opencode_cli_respects_env_override(monkeypatch, tmp_path):
    fake = tmp_path / "opencode-cli.exe"
    fake.write_bytes(b"stub")
    monkeypatch.setenv("OPENCODE_BIN", str(fake))
    assert ap.find_opencode_cli() == str(fake)

    monkeypatch.setenv("OPENCODE_BIN", str(tmp_path / "missing.exe"))
    assert ap.find_opencode_cli() is None


def test_opencode_requires_cli_when_not_skipped(monkeypatch):
    monkeypatch.delenv("SKIP_AI_API", raising=False)
    monkeypatch.delenv("ANALYSIS_SKIP_AI", raising=False)
    monkeypatch.setattr(ap, "find_opencode_cli", lambda: None)
    p = ap.OpenCodeProvider()
    assert p.is_configured() is False
    with pytest.raises(ValueError, match="OpenCode CLI"):
        p.ensure_configured()
    with pytest.raises(ValueError, match="OpenCode CLI"):
        p.generate_report("prompt", {}, model_name="m", temperature=0.1, top_p=1.0, max_tokens=10, web_search=False, deep_think=True)


def test_opencode_skip_stub_does_not_spawn(monkeypatch):
    monkeypatch.setenv("SKIP_AI_API", "1")
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应启动子进程")))
    p = ap.OpenCodeProvider()
    assert p.is_configured() is True
    out = p.generate_report("prompt", {"stock_code": "000001"}, model_name="m", temperature=0.1, top_p=1.0, max_tokens=10, web_search=False, deep_think=True)
    assert out == SKIP_AI_STUB_REPORT and "SKIP_AI_API" in out


def test_opencode_generate_report_runs_cli_and_parses_jsonl(monkeypatch):
    monkeypatch.delenv("SKIP_AI_API", raising=False)
    monkeypatch.delenv("ANALYSIS_SKIP_AI", raising=False)
    monkeypatch.setenv("OPENCODE_MODEL", "opencode-go/deepseek-v4-pro")
    monkeypatch.setattr(ap, "find_opencode_cli", lambda: r"C:\fake\opencode-cli.exe")
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        file_idx = cmd.index("--file")
        seen["task_text"] = open(cmd[file_idx + 1], encoding="utf-8").read()
        lines = [
            {"type": "step_start", "sessionID": "ses_x"},
            {"type": "retry", "attempt": 2},
            {"type": "text", "part": {"type": "text", "text": "第一段分析"}},
            {"type": "tool", "part": {"type": "tool"}},
            {"type": "text", "part": {"type": "text", "text": "第二段 JSON END_OF_REPORT"}},
            {"type": "step_finish", "part": {"type": "step-finish"}},
        ]
        stdout = "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\nnot-json-noise\n"

        class R:
            returncode = 0
            stderr = ""

        R.stdout = stdout
        return R()

    monkeypatch.setattr(ap.subprocess, "run", fake_run)
    p = ap.OpenCodeProvider()
    text = p.generate_report(
        "请分析 {symbol}",
        {"stock_code": "000001", "technical": {"latest_close": 10.0}},
        model_name="deepseek-v4-pro", temperature=0.1, top_p=1.0, max_tokens=128000, web_search=False, deep_think=True,
    )
    assert text == "第一段分析\n第二段 JSON END_OF_REPORT"
    cmd = seen["cmd"]
    assert cmd[0] == r"C:\fake\opencode-cli.exe"
    assert cmd[1:4] == ["run", "--format", "json"]
    assert "--archived" in cmd and "--title" in cmd
    assert cmd[cmd.index("--model") + 1] == "opencode-go/deepseek-v4-pro"
    assert "--file" in cmd and cmd[-1] == ap.OPENCODE_INSTRUCTION
    assert "请分析 {symbol}" in seen["task_text"]
    assert "【日线派生行情快照】" in seen["task_text"] and "000001" in seen["task_text"]
    assert seen["kwargs"]["cwd"]  # 独立临时工作目录，跑完自动清理
    assert seen["kwargs"]["timeout"] == ap.DEFAULT_AGENT_TIMEOUT_SECONDS


def test_opencode_generate_report_error_paths(monkeypatch, tmp_path):
    monkeypatch.delenv("SKIP_AI_API", raising=False)
    monkeypatch.delenv("ANALYSIS_SKIP_AI", raising=False)
    monkeypatch.setattr(ap, "find_opencode_cli", lambda: "opencode-cli")
    p = ap.OpenCodeProvider()

    class R:
        def __init__(self, rc, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: R(1, "", "boom"))
    with pytest.raises(RuntimeError, match="OpenCode 分析失败.*boom"):
        p.generate_report("p", {}, model_name="m", temperature=0.1, top_p=1.0, max_tokens=10, web_search=False, deep_think=True)

    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: R(0, json.dumps({"type": "step_start"}) + "\n", ""))
    with pytest.raises(RuntimeError, match="未返回分析文本"):
        p.generate_report("p", {}, model_name="m", temperature=0.1, top_p=1.0, max_tokens=10, web_search=False, deep_think=True)

    def timeout_run(*a, **k):
        raise ap.subprocess.TimeoutExpired(cmd="opencode-cli", timeout=1)

    monkeypatch.setattr(ap.subprocess, "run", timeout_run)
    with pytest.raises(RuntimeError, match="超时"):
        p.generate_report("p", {}, model_name="m", temperature=0.1, top_p=1.0, max_tokens=10, web_search=False, deep_think=True)


def test_analysis_service_uses_provider_readiness(monkeypatch):
    # 其它用例可能 reload 过 app.* 模块：这里按当前 sys.modules 重新导入，避免拿到旧模块对象。
    from app.services import agent_provider as ap_now
    from app.services import analysis_service as asvc

    monkeypatch.delenv("SKIP_AI_API", raising=False)
    monkeypatch.delenv("ANALYSIS_SKIP_AI", raising=False)
    monkeypatch.setattr(ap_now, "find_opencode_cli", lambda: None)
    provider = ap_now.OpenCodeProvider()
    assert asvc.ai_configured(provider) is False
    with pytest.raises(ValueError, match="OpenCode CLI"):
        asvc._ensure_ai_configured(provider)

    monkeypatch.setattr(ap_now, "find_opencode_cli", lambda: "opencode-cli")
    assert asvc.ai_configured(ap_now.OpenCodeProvider()) is True
    asvc._ensure_ai_configured(ap_now.OpenCodeProvider())  # 不抛
