from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlsplit

import httpx


class ModelError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # offline | crash | timeout | bad_response | config | memory
        self.message = message


def ensure_loopback_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() not in (
        "127.0.0.1",
        "localhost",
        "::1",
    ):
        raise ModelError(
            "config",
            "为保护隐私，模型服务地址必须是本机回环地址（127.0.0.1 / localhost）。",
        )
    return url.rstrip("/")


def validate_remote_http_url(url: str) -> str:
    """Validate user-configured third-party OpenAI-compatible API URL (http/https, any host/LAN)."""
    u = (url or "").strip()
    if any(ch in u for ch in ("\r", "\n", " ")):
        raise ModelError("config", "第三方 API 地址不能包含空白字符。")
    parsed = urlsplit(u)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ModelError("config", "第三方 API 地址必须是合法的 http:// 或 https:// 地址（含主机名）。")
    return u.rstrip("/")


class BaseModelProvider(ABC):
    @abstractmethod
    async def health_check(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.1,
        json_mode: bool = True,
        top_p: float | None = None,
        top_k: int | None = None,
        repeat_penalty: float | None = None,
    ) -> str:
        raise NotImplementedError

    async def close(self) -> None:
        return None


class OpenAICompatibleLocalProvider(BaseModelProvider):
    """Client for local llama.cpp llama-server or local Ollama OpenAI endpoint."""

    def __init__(self, base_url: str, model: str = "local-model", is_ollama: bool = False, api_key: str | None = None, allow_remote: bool = False, label: str = "本地模型"):
        self.base_url = validate_remote_http_url(base_url) if allow_remote else ensure_loopback_url(base_url)
        self.model = model
        self.is_ollama = is_ollama
        self.api_key = api_key
        self.allow_remote = allow_remote
        self.label = label
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(connect=8.0 if self.allow_remote else 5.0, read=180.0, write=30.0, pool=10.0),
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def health_check(self) -> dict[str, Any]:
        client = self._get_client()
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        try:
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            t_out = 6.0 if self.allow_remote else 3.0
            if self.is_ollama:
                resp = await client.get(f"{root}/api/tags", timeout=t_out, headers=headers)
                if resp.status_code == 200:
                    models = [m.get("name", "") for m in resp.json().get("models", [])]
                    return {"reachable": True, "models": models}
                return {"reachable": False, "models": [], "detail": f"HTTP {resp.status_code}"}
            resp = await client.get(f"{self.base_url}/models", timeout=t_out, headers=headers)
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                return {
                    "reachable": True,
                    "models": [m.get("id", "") for m in data if isinstance(m, dict)],
                }
            # Some llama.cpp builds expose /health without /v1/models details.
            h = await client.get(f"{root}/health", timeout=3.0, headers=headers)
            if h.status_code == 200:
                return {"reachable": True, "models": []}
            return {"reachable": False, "models": [], "detail": f"HTTP {resp.status_code}"}
        except httpx.TimeoutException:
            return {"reachable": False, "models": [], "detail": "连接超时"}
        except httpx.HTTPError as exc:
            return {"reachable": False, "models": [], "detail": str(exc)}

    async def chat(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.1,
        json_mode: bool = True,
        top_p: float | None = None,
        top_k: int | None = None,
        repeat_penalty: float | None = None,
    ) -> str:
        client = self._get_client()
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            "cache_prompt": True,
        }
        if top_p is not None:
            payload["top_p"] = top_p
        if top_k is not None:
            payload["top_k"] = top_k
        if repeat_penalty is not None:
            payload["repetition_penalty"] = repeat_penalty
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        for attempt in range(3):
            try:
                headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
                resp = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                raise ModelError("timeout", f"{self.label}响应超时，可能是长句或网络延迟导致。") from exc
            except httpx.HTTPError as exc:
                raise ModelError("offline", f"无法连接{self.label}服务：{exc}") from exc

            if resp.status_code == 400 and json_mode and "response_format" in payload:
                # Older llama.cpp / Ollama / third-party builds may reject response_format; retry without grammar.
                payload.pop("response_format", None)
                json_mode = False
                continue
            if resp.status_code == 400 and any(k in payload for k in ("cache_prompt", "top_k", "repetition_penalty")):
                for opt_k in ("cache_prompt", "top_k", "repetition_penalty"):
                    payload.pop(opt_k, None)
                continue
            if resp.status_code in (502, 503, 504):
                raise ModelError("crash", f"本地模型服务异常（HTTP {resp.status_code}），正在尝试恢复。")
            if resp.status_code >= 500:
                raise ModelError("crash", f"本地模型推理异常（HTTP {resp.status_code}）。")
            if resp.status_code >= 400:
                body = resp.text[:300]
                raise ModelError("bad_response", f"模型服务拒绝了请求（HTTP {resp.status_code}）：{body}")

            try:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ModelError("bad_response", "模型返回格式异常，未包含有效文本。") from exc

            if not isinstance(content, str) or not content.strip():
                raise ModelError("bad_response", "模型返回了空内容。")
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
            return content

        raise ModelError("bad_response", "模型请求失败。")

    async def complete_text(
        self,
        prompt: str,
        max_tokens: int = 512,
        temperature: float = 0.0,
        stop: list[str] | None = None,
    ) -> str:
        """Direct /v1/completions text generation (used by PFML3 translation models such as PLaMo)."""
        client = self._get_client()
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            "cache_prompt": True,
        }
        if stop:
            payload["stop"] = stop

        for _attempt in range(3):
            try:
                headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
                resp = await client.post(f"{self.base_url}/completions", json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                raise ModelError("timeout", f"{self.label}响应超时。") from exc
            except httpx.HTTPError as exc:
                raise ModelError("offline", f"无法连接{self.label}服务：{exc}") from exc

            if resp.status_code == 400 and "cache_prompt" in payload:
                payload.pop("cache_prompt", None)
                continue
            if resp.status_code in (502, 503, 504):
                raise ModelError("crash", f"{self.label}服务异常（HTTP {resp.status_code}）。")
            if resp.status_code >= 500:
                raise ModelError("crash", f"{self.label}推理异常（HTTP {resp.status_code}）。")
            if resp.status_code >= 400:
                raise ModelError("bad_response", f"{self.label}拒绝了请求（HTTP {resp.status_code}）：{resp.text[:200]}")
            try:
                data = resp.json()
                content = data["choices"][0]["text"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ModelError("bad_response", f"{self.label}返回格式异常。") from exc
            if not isinstance(content, str) or not content.strip():
                raise ModelError("bad_response", f"{self.label}返回了空译文。")
            return content

        raise ModelError("bad_response", f"{self.label}请求失败。")


