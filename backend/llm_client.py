from __future__ import annotations

import json
import re
from typing import Any, Optional

import httpx

from backend.models import AppSettings

DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
}


class LLMError(RuntimeError):
    """Raised when a configured LLM request fails."""


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON from a raw model response, stripping markdown code fences if present."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise LLMError("LLM response did not contain a valid JSON object.")


class LLMClient:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings

    @property
    def is_configured(self) -> bool:
        return self.settings.provider != "none" and bool(self.settings.api_key.strip())

    @property
    def resolved_model(self) -> str:
        if self.settings.model.strip():
            return self.settings.model.strip()
        return DEFAULT_MODELS.get(self.settings.provider, "")

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float = 45.0,
    ) -> Optional[dict[str, Any]]:
        if not self.is_configured:
            return None
        raw = await self.complete_text(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            json_mode=True,
            timeout_seconds=timeout_seconds,
        )
        if raw is None:
            return None
        return extract_json_object(raw)

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
        timeout_seconds: float = 45.0,
    ) -> Optional[str]:
        if not self.is_configured:
            return None
        provider = self.settings.provider
        api_key = self.settings.api_key.strip()
        model = self.resolved_model

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            if provider == "gemini":
                return await self._call_gemini(client, api_key, model, system_prompt, user_prompt, json_mode)
            if provider == "openai":
                return await self._call_openai(client, api_key, model, system_prompt, user_prompt, json_mode)
            if provider == "anthropic":
                return await self._call_anthropic(client, api_key, model, system_prompt, user_prompt)
        return None

    async def _call_gemini(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
    ) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        generation_config: dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            generation_config["responseMimeType"] = "application/json"
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": generation_config,
        }
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            raise LLMError(f"Gemini API error ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError("Gemini API returned no candidates.")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)

    async def _call_openai(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
    ) -> str:
        url = "https://api.openai.com/v1/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMError(f"OpenAI API error ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("OpenAI API returned no choices.")
        return choices[0].get("message", {}).get("content", "")

    async def _call_anthropic(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        url = "https://api.anthropic.com/v1/messages"
        payload = {
            "model": model,
            "max_tokens": 3000,
            "temperature": 0.2,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        resp = await client.post(
            url,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMError(f"Anthropic API error ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        blocks = data.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")

    async def test_connection(self) -> dict[str, Any]:
        if not self.is_configured:
            return {"ok": False, "message": "Select an AI provider and enter an API key first."}
        try:
            result = await self.complete_json(
                system_prompt="Return a JSON object with keys 'ok' (boolean) and 'provider' (string).",
                user_prompt=f"Confirm connection for {self.settings.provider} model {self.resolved_model}.",
                timeout_seconds=20.0,
            )
            return {
                "ok": True,
                "provider": self.settings.provider,
                "model": self.resolved_model,
                "response": result,
            }
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
