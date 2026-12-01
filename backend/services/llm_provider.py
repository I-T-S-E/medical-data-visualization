"""LLM Provider 抽象与 DeepSeek 实现（Adapter + Strategy）。

Gateway / Service 只依赖 ``LLMProvider``，不直接依赖 OpenAI SDK：
- 便于替换模型供应商；
- 便于在测试中使用 Mock Provider；
- API Key、模型名、base_url、温度全部来自 .env。
"""

from __future__ import annotations

import logging
import os
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, Iterator, List, Optional

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("llm_provider")

DEFAULT_TIMEOUT = 60
PLACEHOLDER_KEYS = {
    "",
    "your-deepseek-api-key-here",
    "your-api-key",
    "sk-xxx",
}


class LLMError(RuntimeError):
    """LLM 调用基础异常。"""

    code = "LLM_ERROR"


class LLMUnavailable(LLMError):
    code = "LLM_UNAVAILABLE"


class LLMTimeout(LLMError):
    code = "LLM_TIMEOUT"


class LLMCancelled(LLMError):
    code = "LLM_CANCELLED"


class LLMProvider(ABC):
    """流式对话提供者。"""

    name = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """是否具备调用条件（例如 API Key 已配置）。"""

    @abstractmethod
    def stream(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        cancel_event=None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> Iterator[Dict[str, Any]]:
        """逐事件产出：delta / tool_calls / done。"""


def _estimate_usage(prompt_text: str, completion_text: str) -> Dict[str, int]:
    # 粗略估算，真实 usage 由供应商返回时优先使用
    prompt_tokens = max(1, len(prompt_text) // 2)
    completion_tokens = max(1, len(completion_text) // 2)
    return {
        "promptTokens": prompt_tokens,
        "completionTokens": completion_tokens,
        "totalTokens": prompt_tokens + completion_tokens,
        "estimated": True,
    }


class DeepSeekProvider(LLMProvider):
    """DeepSeek OpenAI 兼容接口适配器。"""

    name = "deepseek"

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ):
        self.api_key = (api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY", "")).strip()
        self.base_url = (
            base_url if base_url is not None else os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        ).strip()
        self.model = model or os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
        try:
            self.temperature = float(
                temperature if temperature is not None else os.getenv("DEEPSEEK_TEMPERATURE", "0.3")
            )
        except (TypeError, ValueError):
            self.temperature = 0.3
        try:
            self.max_tokens = int(
                max_tokens if max_tokens is not None else os.getenv("DEEPSEEK_MAX_TOKENS", "2000")
            )
        except (TypeError, ValueError):
            self.max_tokens = 2000
        try:
            self.timeout = int(os.getenv("LLM_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT)))
        except (TypeError, ValueError):
            self.timeout = DEFAULT_TIMEOUT
        self._client = None

    def is_available(self) -> bool:
        return self.api_key not in PLACEHOLDER_KEYS

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=self.timeout,
                max_retries=0,
            )
        return self._client

    def stream(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        cancel_event=None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> Iterator[Dict[str, Any]]:
        if not self.is_available():
            raise LLMUnavailable("DEEPSEEK_API_KEY 未配置，无法调用大模型")

        timeout = max(5, min(int(timeout or self.timeout), self.timeout))
        deadline = time.monotonic() + timeout
        kwargs: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": True,
            "timeout": timeout,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        prompt_text = " ".join(str(m.get("content") or "") for m in messages)
        content_parts: List[str] = []
        tool_calls: Dict[int, Dict[str, Any]] = {}
        finish_reason = None
        usage: Dict[str, Any] = {}

        try:
            stream = self._get_client().chat.completions.create(**kwargs)
            for chunk in stream:
                if cancel_event is not None and cancel_event.is_set():
                    raise LLMCancelled("用户已停止生成")
                if time.monotonic() > deadline:
                    raise LLMTimeout("大模型响应超时（{s}s）".format(s=timeout))

                if getattr(chunk, "usage", None):
                    usage = {
                        "promptTokens": getattr(chunk.usage, "prompt_tokens", 0) or 0,
                        "completionTokens": getattr(chunk.usage, "completion_tokens", 0) or 0,
                        "totalTokens": getattr(chunk.usage, "total_tokens", 0) or 0,
                        "estimated": False,
                    }

                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue

                text = getattr(delta, "content", None)
                if text:
                    content_parts.append(text)
                    yield {"type": "delta", "content": text}

                for tc in getattr(delta, "tool_calls", None) or []:
                    index = int(getattr(tc, "index", 0) or 0)
                    slot = tool_calls.setdefault(
                        index,
                        {
                            "id": "",
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        },
                    )
                    if getattr(tc, "id", None):
                        slot["id"] = tc.id
                    function = getattr(tc, "function", None)
                    if function is not None:
                        if getattr(function, "name", None):
                            slot["function"]["name"] += function.name
                        if getattr(function, "arguments", None):
                            slot["function"]["arguments"] += function.arguments

                if getattr(choice, "finish_reason", None):
                    finish_reason = choice.finish_reason

        except (LLMCancelled, LLMTimeout):
            raise
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if "timeout" in message.lower() or "timed out" in message.lower():
                raise LLMTimeout("大模型响应超时（{s}s）".format(s=timeout)) from exc
            logger.exception("DeepSeek 调用失败")
            raise LLMUnavailable("大模型服务暂不可用：{msg}".format(msg=message[:300])) from exc

        normalized_calls = [tool_calls[i] for i in sorted(tool_calls.keys()) if tool_calls[i]["function"]["name"]]
        if normalized_calls:
            for idx, call in enumerate(normalized_calls):
                if not call.get("id"):
                    call["id"] = "call_{idx}_{ts}".format(idx=idx, ts=int(time.time() * 1000))
            yield {
                "type": "tool_calls",
                "toolCalls": normalized_calls,
                "content": "".join(content_parts),
                "finishReason": finish_reason or "tool_calls",
            }
        else:
            if not usage:
                usage = _estimate_usage(prompt_text, "".join(content_parts))
            yield {
                "type": "done",
                "content": "".join(content_parts),
                "finishReason": finish_reason or "stop",
                "usage": usage,
            }


class NullProvider(LLMProvider):
    """未配置模型时的空实现，业务层据此走本地降级分析。"""

    name = "null"

    def is_available(self) -> bool:
        return False

    def stream(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        cancel_event=None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> Iterator[Dict[str, Any]]:
        raise LLMUnavailable("未配置可用的大模型 Provider")
        yield {}  # pragma: no cover


def build_provider() -> LLMProvider:
    provider = DeepSeekProvider()
    if provider.is_available():
        logger.info("LLM Provider: deepseek (%s)", provider.model)
        return provider
    logger.warning("DEEPSEEK_API_KEY 未配置或仍为占位值，AI 分析将使用本地统计降级")
    return NullProvider()
