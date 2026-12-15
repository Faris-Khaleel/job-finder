from __future__ import annotations

import json
import time

import httpx

from app.config import get_settings
from app.providers.base import LLMProvider, ProviderHealth


class OllamaProvider(LLMProvider):
    """Optional local LLM used only for semantic extraction of unstructured text.

    The pipeline never depends on it: deterministic parsers run first and the
    LLM fills gaps (e.g. classifying an ambiguous team-page block).
    """

    name = "ollama"

    def __init__(self, **kwargs):
        settings = get_settings()
        super().__init__(
            timeout=kwargs.pop("timeout", 60.0),
            rate_limit_per_minute=kwargs.pop("rate_limit_per_minute", 20),
            **kwargs,
        )
        self.base_url = settings.ollama_url.rstrip("/")
        self.model = settings.ollama_model
        self.enabled_flag = settings.ollama_enabled

    def enabled(self) -> bool:
        return self.enabled_flag

    def health_check(self) -> ProviderHealth:
        start = time.monotonic()
        try:
            resp = httpx.get(f"{self.base_url}/api/tags", timeout=4.0)
            ok = resp.status_code == 200
            models = [m.get("name") for m in resp.json().get("models", [])] if ok else []
            detail = f"{len(models)} model(s)" if ok else f"status {resp.status_code}"
        except Exception as exc:
            ok, detail = False, str(exc)
        return ProviderHealth(self.name, ok, detail, int((time.monotonic() - start) * 1000))

    def complete_json(self, prompt: str, schema_hint: str) -> dict | None:
        if not self.enabled_flag:
            return None
        self.limiter.acquire()
        payload = {
            "model": self.model,
            "prompt": f"{prompt}\n\nRespond with JSON only matching: {schema_hint}",
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0},
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(f"{self.base_url}/api/generate", json=payload)
            resp.raise_for_status()
            text = resp.json().get("response", "")
            self.record_usage("generate", success=True)
            return json.loads(text)
        except Exception as exc:
            self.record_usage("generate", success=False, error=str(exc))
            return None
