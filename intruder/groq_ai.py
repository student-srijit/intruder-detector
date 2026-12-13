"""AI triage with Groq (vision LLM). Replaces Gemini.

For every flagged event we send the snapshot + the rule that fired to a Groq-hosted vision model and
ask: is this actually a threat, or normal activity (staff, delivery, someone passing)?
That second opinion is what cuts false alarms.

Needs  GROQ_API_KEY  (free key: https://console.groq.com/keys).
Optional backup: OPENROUTER_API_KEY (free key: https://openrouter.ai/keys). When Groq is rate-limited or failing, the same
snapshot is sent to a free vision model on OpenRouter instead, so the AI check keeps working.
Model is configurable (env GROQ_VISION_MODEL) because Groq rotates its model lineup; check
https://console.groq.com/docs/vision for the current vision model ids.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time

import cv2
import requests

def parse_duration(text: str) -> float:
    """'17.032s' -> 17.0, '54m43.2s' -> 3283.2, '1h2m' -> 3720 (Groq's rate-limit reset headers)."""
    total = 0.0
    for num, unit in re.findall(r"([\d.]+)\s*(ms|h|m|s)", text or ""):
        total += float(num) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
    return total


PROMPT = """You are a security analyst reviewing one CCTV frame.
An automatic rule flagged this event: {rule} ({details}).
Zone: {zone}. Local time: {time}.

Look at the image and decide if this is a real security threat or normal activity
(e.g. an employee, a visitor walking through, a delivery, someone just passing by).
Be conservative about calling things 'high' unless behaviour is clearly suspicious
(trespassing, hiding the face, forcing entry, climbing, fighting, person collapsed).

Reply with ONLY a JSON object, no markdown:
{{"threat_level": "low" | "medium" | "high",
  "description": "<one sentence about what the person(s) are doing>",
  "reason": "<short justification>"}}"""


# Free vision models on OpenRouter, in order of preference (ids change often: OPENROUTER_MODEL overrides, and the
# list is checked against OpenRouter's live catalogue at start-up). Google models are deliberately not used.
OPENROUTER_CANDIDATES = [
    "meta/muse-ember-1.1:free",
    "nvidia/nemotron-3.5-super-vl:free",
]


class OpenRouterBackup:
    """Free-tier backup for Groq, plain HTTPS (no extra dependency). OpenAI-style chat API with image input."""
    URL = "https://openrouter.ai/api/v1"

    def __init__(self, key: str, model: str = ""):
        self.key = key
        self.models = [model] if model else list(OPENROUTER_CANDIDATES)
        self.blocked_until = 0.0
        self.calls = 0
        self._pick_model(bool(model))

    def _pick_model(self, forced: bool):
        if forced:
            return
        try:   # keep only candidates that exist now; else any free model that accepts images
            data = requests.get(f"{self.URL}/models", timeout=10).json().get("data", [])
            live = {m["id"]: m for m in data}
            ok = [m for m in self.models if m in live]
            if not ok:
                ok = [i for i, m in live.items() if i.endswith(":free") and not i.startswith("google/")
                      and "image" in (m.get("architecture", {}).get("input_modalities") or [])][:4]
            if ok:
                self.models = ok
        except Exception:  # noqa: BLE001
            pass

    @property
    def model(self) -> str:
        return self.models[0] if self.models else ""

    def ask(self, prompt: str, b64: str, max_tokens: int = 1500) -> str | None:
        if time.time() < self.blocked_until or not self.models:
            return None
        body = {"messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}],
                "temperature": 0.1,
                "max_tokens": max_tokens,                 # the free models are reasoning models: they need room to think
                "reasoning": {"effort": "low"}}
        for _ in range(len(self.models)):
            try:
                r = requests.post(f"{self.URL}/chat/completions", timeout=45,
                                  headers={"Authorization": f"Bearer {self.key}"},
                                  json={**body, "model": self.model})
            except Exception as e:  # noqa: BLE001
                print(f"[openrouter] call failed: {e.__class__.__name__}")
                return None
            if r.status_code == 429:
                self.blocked_until = time.time() + (900.0 if "per-day" in r.text.lower() or "per day" in r.text.lower() else 60.0)
                print("[openrouter] rate limit reached: backup AI paused (events follow the rules only)")
                return None
            if r.status_code in (400, 404) and len(self.models) > 1:   # model retired / no image support: next one
                print(f"[openrouter] {self.model} unavailable ({r.status_code}), trying the next free model")
                self.models.append(self.models.pop(0))
                continue
            if r.status_code != 200:
                print(f"[openrouter] call failed: HTTP {r.status_code} {r.text[:160]}")
                return None
            try:
                self.calls += 1
                ch = r.json()["choices"][0]
                if not ch["message"].get("content") and ch.get("finish_reason") == "length":
                    print("[openrouter] reply cut off while thinking (token limit)")
                return ch["message"].get("content")
            except (KeyError, IndexError, ValueError):
                return None
        return None


class GroqTriage:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = None
        self._lock = threading.Lock()
        self._last_call = 0.0
        self._blocked_until = 0.0     # set when Groq says 429: stop calling until it lets us back in
        self.calls = 0
        self.fallback = None
        self.last_provider = ""
        orkey = os.environ.get("OPENROUTER_API_KEY")
        if cfg.groq_enabled and orkey:
            self.fallback = OpenRouterBackup(orkey, os.environ.get("OPENROUTER_MODEL", ""))
            print(f"[openrouter] backup AI on, model = {self.fallback.model or 'none found'}")
        key = os.environ.get("GROQ_API_KEY")
        if not (cfg.groq_enabled and key):
            if not self.fallback:
                print("[groq] disabled (no GROQ_API_KEY or groq_enabled=False): alerts will use rules only")
            return
        try:
            from groq import Groq
            self.client = Groq(api_key=key)
            print(f"[groq] triage on, model = {cfg.groq_model}")
            try:   # Groq rotates its lineup: warn early instead of failing on the first real alert
                ids = {m.id for m in self.client.models.list().data}
                if cfg.groq_model not in ids:
                    print(f"[groq] WARNING: model '{cfg.groq_model}' is not available on your key. Set GROQ_VISION_MODEL "
                          f"to a vision-capable one from: {sorted(ids)}")
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            print(f"[groq] disabled ({e})")

    @property
    def available(self) -> bool:
        return self.client is not None or self.fallback is not None

    @staticmethod
    def _jpeg_b64(img, max_side=768) -> str:   # ~450 tokens/image instead of ~800: the free tier is token-limited
        h, w = img.shape[:2]
        s = max_side / max(h, w)
        if s < 1:
            img = cv2.resize(img, (int(w * s), int(h * s)))
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return base64.b64encode(buf.tobytes()).decode()

    def triage(self, image, event) -> dict | None:
        """Returns {'threat_level','description','reason'} or None on failure."""
        prompt = PROMPT.format(rule=event.type, details=event.details,
                               zone=event.zone or "n/a", time=f"{event.ts:%Y-%m-%d %H:%M}")
        return self._parse(self.ask(image, prompt, 250))

    def ask(self, image, prompt: str, max_tokens: int = 250) -> str | None:
        """One vision question -> raw text. Groq first; if Groq is rate-limited, paused or failing, the free OpenRouter
        backup (when configured) gets the same image. None = no AI answered (callers fall back to rules only)."""
        if not self.available:
            return None
        text = self._groq(image, prompt, max_tokens) if self.client is not None else None
        if text:
            self.last_provider = "groq"
            return text
        if self.fallback is not None:
            with self._lock:
                text = self.fallback.ask(prompt, self._jpeg_b64(image, self.cfg.groq_image_side),
                                         max(1500, 6 * max_tokens))
            if text:
                self.last_provider = "openrouter"
                print(f"[ai] Groq unavailable: answer came from OpenRouter ({self.fallback.model})")
                return text
        return None

    def _groq(self, image, prompt, max_tokens=250) -> str | None:
        with self._lock:  # serialize + rate-limit (free tier has per-minute caps)
            if time.time() < self._blocked_until:
                return None            # paused after a 429: the caller falls back (OpenRouter, else rules only)
            wait = self.cfg.groq_min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()
            try:
                resp = self.client.chat.completions.create(
                    model=self.cfg.groq_model,
                    messages=[{"role": "user", "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {
                            "url": f"data:image/jpeg;base64,{self._jpeg_b64(image, self.cfg.groq_image_side)}"}},
                    ]}],
                    temperature=0.1,
                    max_tokens=max_tokens,
                )
                self.calls += 1
                return resp.choices[0].message.content
            except Exception as e:  # noqa: BLE001
                if getattr(e, "status_code", None) == 429:
                    pause = self._pause_seconds(e)
                    self._blocked_until = time.time() + pause
                    print(f"[groq] rate limit reached: AI check paused for {pause:.0f}s "
                          f"(events meanwhile follow the rules only)")
                else:
                    print(f"[groq] call failed: {e.__class__.__name__}: {str(e)[:200]}")
                return None

    @staticmethod
    def _pause_seconds(err) -> float:
        """How long to stay away after a 429: Groq's own hint, else 60 s; a DAILY limit pauses 15 min."""
        if "per day" in str(err).lower():
            return 900.0
        headers = getattr(getattr(err, "response", None), "headers", None) or {}
        hint = parse_duration(headers.get("retry-after", "")) or parse_duration(headers.get("x-ratelimit-reset-tokens", ""))
        if headers.get("retry-after") and not hint:
            try:
                hint = float(headers["retry-after"])
            except ValueError:
                pass
        return min(max(hint + 1.0, 5.0), 900.0) if hint else 60.0

    @staticmethod
    def _parse(text: str) -> dict | None:
        m = re.search(r"\{.*\}", text or "", re.S)
        if not m:
            return None
        try:
            d = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
        lvl = str(d.get("threat_level", "")).lower().strip()
        if lvl not in ("low", "medium", "high"):
            return None
        return {"threat_level": lvl,
                "description": str(d.get("description", ""))[:300],
                "reason": str(d.get("reason", ""))[:300]}
