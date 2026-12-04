import os
import json
import sys
import base64
import logging
from pathlib import Path
from typing import Optional

from openai import OpenAI

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("nvidia_client")

def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR     = _get_base_dir()
API_KEY_PATH = BASE_DIR / "config" / "api_keys.json"

NVIDIA_BASE_URL      = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL        = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_VISION_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
DEFAULT_MAX_TOKENS   = 1024
DEFAULT_TEMPERATURE  = 0.6

def _load_api_key() -> str:
    env_key = os.environ.get("NVIDIA_API_KEY", "").strip()
    try:
        with open(API_KEY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        key = (data.get("nvidia_api_key") or data.get("openrouter_api_key") or env_key).strip()
        if not key:
            raise ValueError("nvidia_api_key is empty in api_keys.json")
        return key
    except FileNotFoundError:
        if env_key:
            return env_key
        raise RuntimeError(f"api_keys.json not found at: {API_KEY_PATH}")
    except Exception as e:
        if env_key:
            return env_key
        raise RuntimeError(f"Failed to load NVIDIA API key: {e}")

class OpenRouterClient:
    def __init__(self) -> None:
        self._api_key: Optional[str] = None
        self._client: Optional[OpenAI] = None

    def _get_client(self) -> OpenAI:
        if self._client is None:
            self._api_key = _load_api_key()
            self._client = OpenAI(base_url=NVIDIA_BASE_URL, api_key=self._api_key)
        return self._client

    def chat(
        self,
        prompt: str,
        system: str = (
            "You are a component of MARK XXV, an AI assistant inspired by DEXTER. "
            "Be concise, helpful, and precise."
        ),
        model: Optional[str] = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = DEFAULT_TEMPERATURE,
    ) -> str:
        target_model = model or DEFAULT_MODEL
        logger.info(f"[NVIDIA] Sending chat request to {target_model} (prompt length: {len(prompt)})")
        try:
            resp = self._get_client().chat.completions.create(
                model=target_model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            logger.error(f"[NVIDIA] Chat failed: {e}")
            raise RuntimeError(f"NVIDIA API error: {e}")

    def chat_json(
        self,
        prompt: str,
        system: str = (
            "Return ONLY valid JSON. "
            "No markdown fences, no extra text, no explanation."
        ),
        model: Optional[str] = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> dict:
        target_model = model or DEFAULT_MODEL
        logger.info(f"[NVIDIA] Sending JSON chat request to {target_model}")
        try:
            resp = self._get_client().chat.completions.create(
                model=target_model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
                max_tokens=max_tokens,
            )
            raw = (resp.choices[0].message.content or "").strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[-1]
                if raw.endswith("```"):
                    raw = raw[:-3]
                raw = raw.strip()
            return json.loads(raw)
        except Exception as e:
            logger.error(f"[NVIDIA] JSON Chat failed: {e}")
            raise ValueError(f"NVIDIA JSON parse failed: {e}")

    def vision(
        self,
        prompt: str,
        image_b64: str,
        mime: str = "image/png",
        system: str = "Analyze the image and describe what you see clearly and concisely.",
        model: Optional[str] = None,
        max_tokens: int = 1024,
    ) -> str:
        target_model = model or DEFAULT_VISION_MODEL
        logger.info(f"[NVIDIA] Sending vision request to {target_model}")
        try:
            resp = self._get_client().chat.completions.create(
                model=target_model,
                messages=[
                    {"role": "system", "content": system},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}},
                        ],
                    },
                ],
                temperature=0.2,
                max_tokens=max_tokens,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            logger.error(f"[NVIDIA] Vision failed: {e}")
            raise RuntimeError(f"NVIDIA API error: {e}")

    def vision_from_file(
        self,
        prompt: str,
        image_path: str,
        system: str = "Analyze the image and describe what you see clearly and concisely.",
        model: Optional[str] = None,
        max_tokens: int = 1024,
    ) -> str:
        path = Path(image_path)
        mime_map = {
            ".png":  "image/png",
            ".jpg":  "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif":  "image/gif",
        }
        mime = mime_map.get(path.suffix.lower(), "image/png")

        with open(path, "rb") as f:
            image_b64 = base64.b64encode(f.read()).decode("utf-8")

        return self.vision(prompt, image_b64, mime, system, model, max_tokens)

    def multi_turn(
        self,
        messages: list[dict],
        model: Optional[str] = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = DEFAULT_TEMPERATURE,
    ) -> str:
        target_model = model or DEFAULT_MODEL
        logger.info(f"[NVIDIA] Sending multi-turn request to {target_model} ({len(messages)} messages)")
        try:
            resp = self._get_client().chat.completions.create(
                model=target_model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            logger.error(f"[NVIDIA] Multi-turn failed: {e}")
            raise RuntimeError(f"NVIDIA API error: {e}")

    def available_models(self) -> dict:
        return {
            "text_models":   [DEFAULT_MODEL],
            "vision_models": [DEFAULT_VISION_MODEL],
            "rate_limited":  [],
            "total_text":    1,
            "total_vision":  1,
        }

client = OpenRouterClient()

if __name__ == "__main__":
    print("=" * 55)
    print("  MARK XXV — Gemini Client Self-Test")
    print("=" * 55)

    print("\n[TEST 1] Basic chat...")
    try:
        reply = client.chat("Introduce yourself in one sentence.")
        print(f"  Response : {reply}")
        print(f"  Status   : PASS ✓")
    except Exception as e:
        print(f"  Status   : FAIL ✗ — {e}")

    print("\n[TEST 2] JSON mode...")
    try:
        data = client.chat_json(
            'List 3 programming languages. Format: {"languages": ["a", "b", "c"]}',
            system="Return only valid JSON. No extra text."
        )
        print(f"  Response : {data}")
        print(f"  Status   : PASS ✓")
    except Exception as e:
        print(f"  Status   : FAIL ✗ — {e}")

    print("\n[TEST 3] Multi-turn conversation...")
    try:
        history = [
            {"role": "system",    "content": "You are a helpful assistant. Be brief."},
            {"role": "user",      "content": "My name is Tony."},
            {"role": "assistant", "content": "Hello Tony, how can I help you?"},
            {"role": "user",      "content": "What is my name?"},
        ]
        reply = client.multi_turn(history)
        print(f"  Response : {reply}")
        print(f"  Status   : PASS ✓")
    except Exception as e:
        print(f"  Status   : FAIL ✗ — {e}")

    print("\n[TEST 4] Model pool info...")
    info = client.available_models()
    print(f"  Text models   : {info['total_text']}")
    print(f"  Vision models : {info['total_vision']}")
    print(f"  Rate limited  : {info['rate_limited'] or 'none'}")
    print(f"  Status        : PASS ✓")

    print("\n" + "=" * 55)
    print("  All tests complete.")
    print("=" * 55)
