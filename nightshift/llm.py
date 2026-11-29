"""One client for any OpenAI-compatible chat API: Ollama (local, free), Groq, Gemini, OpenRouter, Anthropic.

Configure with environment variables:
    NIGHTSHIFT_LLM      ollama | groq | gemini | openrouter | anthropic | custom   (default: ollama)
    NIGHTSHIFT_MODEL    model name (required except for ollama)
    NIGHTSHIFT_API_KEY  key (or the provider's own variable, e.g. GROQ_API_KEY)
    NIGHTSHIFT_BASE_URL only for custom
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env_file(path=ENV_FILE):
    """KEY=value lines from .env (kept out of git). Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env_file()

PRESETS = {
    # name: (base_url, default_model, key_env)
    "ollama": ("http://localhost:11434/v1", "qwen2.5-coder:7b", None),
    "groq": ("https://api.groq.com/openai/v1", None, "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", None, "GEMINI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", None, "OPENROUTER_API_KEY"),
    "anthropic": ("https://api.anthropic.com/v1", "claude-sonnet-5-5", "ANTHROPIC_API_KEY"),
    "custom": (None, None, None),
}


class LLMError(RuntimeError):
    pass


class _Unavailable(Exception):
    """This model can't serve us right now (quota, overload, timeouts)."""


class ChatClient:
    """chat(messages, tools) -> assistant message dict (OpenAI shape, may contain tool_calls)."""

    def __init__(self, provider=None, model=None, api_key=None, base_url=None):
        self.provider = provider or os.environ.get("NIGHTSHIFT_LLM", "ollama")
        if self.provider not in PRESETS:
            raise LLMError(f"unknown provider {self.provider}; pick one of {', '.join(PRESETS)}")
        p_url, p_model, key_env = PRESETS[self.provider]
        self.base_url = (base_url or os.environ.get("NIGHTSHIFT_BASE_URL") or p_url or "").rstrip("/")
        self.model = model or os.environ.get("NIGHTSHIFT_MODEL") or p_model
        self.api_key = api_key or os.environ.get("NIGHTSHIFT_API_KEY") or (key_env and os.environ.get(key_env))
        if not self.base_url:
            raise LLMError("set NIGHTSHIFT_BASE_URL for the custom provider")
        if not self.model:
            raise LLMError(f"set NIGHTSHIFT_MODEL to a model name for {self.provider}")
        if self.provider != "ollama" and not self.api_key:
            raise LLMError(f"no API key: set NIGHTSHIFT_API_KEY{' or ' + key_env if key_env else ''}")
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._http = httpx.Client(timeout=httpx.Timeout(150, connect=15))
        default_gap = "4" if self.provider in ("gemini", "groq", "openrouter") else "0"
        self.min_interval = float(os.environ.get("NIGHTSHIFT_MIN_INTERVAL", default_gap))
        self._last_call = 0.0
        self.waited_s = 0.0
        fb = os.environ.get("NIGHTSHIFT_FALLBACK_MODELS", "")
        self.models = [self.model] + [m.strip() for m in fb.split(",") if m.strip() and m.strip() != self.model]
        self.models_used = set()
        self.switches = []

    @property
    def label(self):
        used = sorted(self.models_used) or [self.model]
        return f"{self.provider}:{'+'.join(used)}"

    def chat(self, messages, tools):
        """Try the current model; if it is out of quota or down, move to the next fallback model."""
        while True:
            try:
                msg = self._chat_one(messages, tools)
                self.models_used.add(self.model)
                return msg
            except _Unavailable as e:
                i = self.models.index(self.model)
                if i + 1 >= len(self.models):
                    raise LLMError(str(e)) from None
                self.switches.append({"from": self.model, "to": self.models[i + 1], "why": str(e)[:200]})
                self.model = self.models[i + 1]

    def _chat_one(self, messages, tools):
        body = {"model": self.model, "messages": messages, "tools": tools}
        if os.environ.get("NIGHTSHIFT_REASONING"):  # e.g. low | medium | high (Gemini maps to thinking level)
            body["reasoning_effort"] = os.environ["NIGHTSHIFT_REASONING"]
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        delay = 5
        for attempt in range(5):
            gap = self.min_interval - (time.time() - self._last_call)
            if gap > 0:
                time.sleep(gap)  # stay under free-tier requests-per-minute
            self._last_call = time.time()
            try:
                r = self._http.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
            except httpx.TransportError as e:
                if self.provider == "ollama":
                    raise LLMError("can't reach Ollama at localhost:11434; is it running?") from e
                if attempt < 2:
                    time.sleep(delay)
                    continue
                raise _Unavailable(f"{self.model}: network error / timeout: {type(e).__name__}") from e
            if r.status_code in (429, 500, 502, 503, 529):
                text = r.text
                if r.status_code == 429 and re.search(r"PerDay|per day|daily", text, re.I):
                    raise _Unavailable(f"{self.provider} daily free quota used up for {self.model}; "
                                       "it resets at midnight Pacific time, or switch NIGHTSHIFT_MODEL")
                # free tiers rate-limit hard: honour the server's hint, else back off
                hint = re.search(r'retry in ([\d.]+)s|"retryDelay":\s*"([\d.]+)s"', text)
                wait = float(r.headers.get("retry-after") or (hint and (hint.group(1) or hint.group(2))) or delay)
                self.waited_s += min(wait, 90)
                time.sleep(min(wait, 90))
                delay = min(delay * 2, 60)
                continue
            if r.status_code >= 400:
                raise LLMError(f"{self.provider} returned {r.status_code}: {r.text[:400]}")
            data = r.json()
            u = data.get("usage") or {}
            self.usage["calls"] += 1
            self.usage["prompt_tokens"] += u.get("prompt_tokens", 0)
            self.usage["completion_tokens"] += u.get("completion_tokens", 0)
            msg = data["choices"][0]["message"]
            return {"role": "assistant", "content": msg.get("content") or "",
                    "tool_calls": msg.get("tool_calls") or []}
        raise _Unavailable(f"{self.model} kept rate-limiting or was overloaded")


def list_models(provider=None):
    """Model ids the key can see (works for Gemini, Groq, OpenRouter, Ollama)."""
    p = provider or os.environ.get("NIGHTSHIFT_LLM", "ollama")
    base, _, key_env = PRESETS[p]
    base = (os.environ.get("NIGHTSHIFT_BASE_URL") or base).rstrip("/")
    key = os.environ.get("NIGHTSHIFT_API_KEY") or (key_env and os.environ.get(key_env))
    r = httpx.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=30)
    if r.status_code >= 400:
        raise LLMError(f"listing models failed ({r.status_code}): {r.text[:300]}")
    return sorted(m["id"].removeprefix("models/") for m in r.json().get("data", []))


def check():
    """python -m nightshift.llm check : show models, then one tool call with NIGHTSHIFT_MODEL."""
    provider = os.environ.get("NIGHTSHIFT_LLM", "ollama")
    print(f"provider: {provider}")
    try:
        models = list_models(provider)
    except (LLMError, httpx.HTTPError) as e:
        print(f"could not list models: {e}")
        return 1
    chat_models = [m for m in models if not any(x in m for x in ("embedding", "image", "tts", "veo", "imagen", "aqa"))]
    print("models your key can use:\n  " + "\n  ".join(chat_models or models))
    if not os.environ.get("NIGHTSHIFT_MODEL") and not PRESETS[provider][1]:
        print("\nnow set NIGHTSHIFT_MODEL in .env to one of these and run check again")
        return 0
    c = ChatClient()
    tool = {"type": "function", "function": {
        "name": "get_order", "description": "Look up an order by id",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "integer"}}, "required": ["order_id"]}}}
    t = time.time()
    msg = c.chat([{"role": "user", "content": "Look up order 42 using the tool."}], [tool])
    ok = bool(msg["tool_calls"]) and msg["tool_calls"][0]["function"]["name"] == "get_order"
    print(f"\n{c.label}: tool call {'OK' if ok else 'NOT made'} in {time.time() - t:.1f}s"
          + (f" -> {msg['tool_calls'][0]['function']['arguments']}" if ok else f" (said: {msg['content'][:200]})"))
    return 0 if ok else 1


def parse_args(tool_call):
    raw = tool_call["function"].get("arguments") or "{}"
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_invalid_json": raw}


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        sys.exit(check())
    print("usage: python -m nightshift.llm check")
