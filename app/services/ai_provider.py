from __future__ import annotations

import json
import socket

from openai import OpenAI

from app.config import get_settings
from app.utils import sanitize_for_json


class AIProvider:
    def __init__(self) -> None:
        self.settings = get_settings()

    def generate_report(
        self,
        prompt: str,
        market_context: dict,
        model_name: str,
        temperature: float,
        top_p: float,
        max_tokens: int,
        web_search: bool,
        deep_think: bool,
    ) -> str:
        if not (self.settings.deepseek_api_key or "").strip():
            raise RuntimeError("未配置 DEEPSEEK_API_KEY，无法调用 DeepSeek。请在 .env 中设置有效密钥。")

        old_timeout = socket.getdefaulttimeout()
        socket.setdefaulttimeout(None)
        try:
            client = OpenAI(
                api_key=self.settings.deepseek_api_key,
                base_url=self.settings.deepseek_base_url,
                timeout=self.settings.request_timeout_seconds,
            )
            user_content = prompt
            if market_context:
                safe = sanitize_for_json(market_context)
                snap = json.dumps(safe, ensure_ascii=False)
                user_content = (
                    f"{prompt}\n\n---\n【日线派生行情快照】"
                    "（技术指标、近10日 OHLCV、东财个股信息字段；与生成本段使用的日线一致，"
                    "可与上文「行情结构化摘要」交叉校验。字段为空表示接口未返回或清洗后不可用。）\n"
                    f"{snap}"
                )

            messages = [
                {
                    "role": "system",
                    "content": "你是严谨的中国A股价值投资分析师。必须遵守无未来信息原则，最终输出上述JSON格式并以END_OF_REPORT结尾。",
                },
                {"role": "user", "content": user_content},
            ]
            extra_body: dict = {}
            if web_search:
                extra_body["web_search"] = True
            if deep_think:
                extra_body["deep_think"] = True

            request_args = {
                "model": model_name or self.settings.deepseek_model,
                "temperature": temperature,
                "top_p": top_p,
                "max_tokens": max_tokens,
                "messages": messages,
            }
            if extra_body:
                request_args["extra_body"] = extra_body

            response = client.chat.completions.create(**request_args)
        finally:
            socket.setdefaulttimeout(old_timeout)
        return response.choices[0].message.content or ""
