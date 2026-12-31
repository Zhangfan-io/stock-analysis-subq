# -*- coding: utf-8 -*-
"""批量分析引擎通道：OpenCode（默认）与旧 DeepSeek 直连的切换。

- ``ANALYSIS_PROVIDER=opencode``（默认）：调用本机 OpenCode CLI
  （``opencode run --format json --archived --file task.md ...``）分析每只股票；
  不需要 ``DEEPSEEK_API_KEY``，使用 OpenCode 自己的登录态与模型配置。
- ``ANALYSIS_PROVIDER=deepseek``：沿用 ``AIProvider``（OpenAI SDK 直连 DeepSeek 兼容接口，需要 key）。
- ``SKIP_AI_API=1``：测试/排障桩，不调用任何外部命令或 API。

将来接入 Codex / Claude Code 等 agent：实现与 ``generate_report(...)`` 相同签名的方法，
再加 ``is_configured()`` / ``ensure_configured()``，并在 ``create_analysis_provider`` 注册即可；
``AnalysisService`` 与存储层不需要改动。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.services.ai_provider import (
    AIProvider,
    SKIP_AI_STUB_REPORT,
    skip_ai_api_enabled,
)

logger = logging.getLogger(__name__)

PROVIDER_OPENCODE = "opencode"
PROVIDER_DEEPSEEK = "deepseek"
SUPPORTED_PROVIDERS = (PROVIDER_OPENCODE, PROVIDER_DEEPSEEK)
DEFAULT_PROVIDER = PROVIDER_OPENCODE
DEFAULT_AGENT_TIMEOUT_SECONDS = 600.0

# 传给 OpenCode 的短指令；真正的任务提示词与数据都在附件 task.md 里（避免 Windows 命令行长度上限）。
OPENCODE_INSTRUCTION = (
    "请严格按附件 task.md 的要求完成这只股票的分析，并直接输出最终报告全文"
    "（以 END_OF_REPORT 结尾）。不要调用任何工具，不要读取/创建/修改任何文件，不要反问。"
)


def provider_name() -> str:
    """当前批量分析通道名（ANALYSIS_PROVIDER，默认 opencode）。"""
    return (os.getenv("ANALYSIS_PROVIDER") or DEFAULT_PROVIDER).strip().lower() or DEFAULT_PROVIDER


def _agent_timeout_seconds() -> float:
    raw = (os.getenv("ANALYSIS_AGENT_TIMEOUT_SECONDS") or "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return DEFAULT_AGENT_TIMEOUT_SECONDS


def _desktop_cli_roots() -> list[Path]:
    roots: list[Path] = []
    appdata = os.getenv("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "ai.opencode.desktop" / "cli")
    local = os.getenv("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "ai.opencode.desktop" / "cli")
        roots.append(Path(local) / "Programs" / "opencode")
    return roots


def find_opencode_cli() -> str | None:
    """定位 OpenCode CLI：OPENCODE_BIN → PATH → 桌面版自带 CLI → 常见安装目录。"""
    env_bin = (os.getenv("OPENCODE_BIN") or "").strip()
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return str(p)
        return shutil.which(env_bin)
    for name in ("opencode-cli", "opencode"):
        found = shutil.which(name)
        if found:
            return found
    for root in _desktop_cli_roots():
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir(), key=lambda x: x.name, reverse=True):
            if child.is_file():
                if child.suffix.lower() == ".exe" and child.stem.lower() in ("opencode-cli", "opencode"):
                    return str(child)
                continue
            for exe in ("opencode-cli.exe", "opencode.exe", "opencode-cli", "opencode"):
                cand = child / exe
                if cand.is_file():
                    return str(cand)
    home = Path.home()
    for cand in (
        home / ".opencode" / "bin" / "opencode",
        home / ".local" / "share" / "opencode" / "bin" / "opencode",
        home / ".cache" / "opencode" / "bin" / "opencode",
    ):
        if cand.is_file():
            return str(cand)
    return None


def build_user_content(prompt: str, market_context: dict | None) -> str:
    """与 AIProvider 相同的「提示词 + 日线派生行情快照」拼接。"""
    if not market_context:
        return prompt
    from app.utils import sanitize_for_json

    safe = sanitize_for_json(market_context)
    snap = json.dumps(safe, ensure_ascii=False)
    return (
        f"{prompt}\n\n---\n【日线派生行情快照】"
        "（技术指标、近10日 OHLCV、东财个股信息字段；与生成本段使用的日线一致，"
        "可与上文「行情结构化摘要」交叉校验。字段为空表示接口未返回或清洗后不可用。）\n"
        f"{snap}"
    )


def parse_opencode_events(stdout: str) -> tuple[str, list[str]]:
    """解析 ``opencode run --format json`` 的 JSONL 事件流 → (文本, 错误片段列表)。"""
    texts: list[str] = []
    errors: list[str] = []
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        typ = ev.get("type")
        if typ == "text":
            part = ev.get("part")
            text = part.get("text") if isinstance(part, dict) else None
            if isinstance(text, str) and text:
                texts.append(text)
        elif typ == "error":
            err = ev.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("type") or err.get("name")
                if msg:
                    errors.append(str(msg))
            elif err:
                errors.append(str(err))
    return "\n".join(texts).strip(), errors


class OpenCodeProvider:
    """调用本机 OpenCode CLI 执行单只股票批量分析（无需 API key）。"""

    name = PROVIDER_OPENCODE

    def is_configured(self) -> bool:
        return skip_ai_api_enabled() or find_opencode_cli() is not None

    def ensure_configured(self) -> None:
        if skip_ai_api_enabled():
            return
        if find_opencode_cli() is None:
            raise ValueError(
                "未找到 OpenCode CLI，无法执行批量分析。请安装/启动 OpenCode，"
                "或在 .env 设置 OPENCODE_BIN 指向 opencode-cli 可执行文件。"
            )

    def generate_report(
        self,
        prompt: str,
        market_context: dict,
        model_name: str | None = None,
        temperature: float = 0.1,
        top_p: float = 1.0,
        max_tokens: int | None = None,
        web_search: bool = False,
        deep_think: bool = True,
    ) -> str:
        if skip_ai_api_enabled():
            logger.warning("SKIP_AI_API 已启用，跳过 OpenCode 请求（返回本地桩文本）")
            return SKIP_AI_STUB_REPORT
        self.ensure_configured()
        cli = find_opencode_cli()
        if not cli:
            raise RuntimeError("未找到 OpenCode CLI")
        user_content = build_user_content(prompt, market_context)
        timeout = _agent_timeout_seconds()
        with tempfile.TemporaryDirectory(prefix="stock_analysis_") as tmp:
            task_path = Path(tmp) / "task.md"
            task_path.write_text(user_content, encoding="utf-8")
            cmd: list[str] = [
                cli,
                "run",
                "--format",
                "json",
                "--archived",
                "--title",
                "AI Stock Lab 批量分析",
            ]
            model = (os.getenv("OPENCODE_MODEL") or "").strip()
            if model:
                cmd += ["--model", model]
            agent = (os.getenv("OPENCODE_AGENT") or "").strip()
            if agent:
                cmd += ["--agent", agent]
            cmd += ["--file", str(task_path), OPENCODE_INSTRUCTION]
            creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    creationflags=creationflags,
                )
            except FileNotFoundError as exc:
                raise RuntimeError(f"OpenCode CLI 不存在：{cli}") from exc
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(f"OpenCode 分析超时（{int(timeout)} 秒）") from exc
            except OSError as exc:
                raise RuntimeError(f"无法启动 OpenCode CLI：{exc}") from exc
        text, errors = parse_opencode_events(proc.stdout)
        if proc.returncode != 0:
            detail = errors[-1] if errors else ((proc.stderr or proc.stdout or "").strip()[-400:] or f"exit {proc.returncode}")
            raise RuntimeError(f"OpenCode 分析失败（退出码 {proc.returncode}）：{detail}")
        if not text:
            detail = errors[-1] if errors else ((proc.stderr or "").strip()[-400:] or "无文本输出")
            raise RuntimeError(f"OpenCode 未返回分析文本：{detail}")
        return text


def create_analysis_provider(name: str | None = None):
    """按 ANALYSIS_PROVIDER 创建批量分析引擎实例（opencode | deepseek）。"""
    key = (name or provider_name()).strip().lower()
    if key in ("opencode", "open-code", "opencode-cli"):
        return OpenCodeProvider()
    if key in ("deepseek", "openai", "openai-compatible"):
        return AIProvider()
    raise ValueError(f"不支持的 ANALYSIS_PROVIDER：{key}（可选：{', '.join(SUPPORTED_PROVIDERS)}）")
