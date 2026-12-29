"""Dynamic Gemini API key pool with automatic failover and round-robin rotation.

Loads ALL available keys from environment / .env without a hardcoded count:
1. Comma-separated `GEMINI_API_KEYS=k1,k2,k3,...`
2. Single `GEMINI_API_KEY=...`
3. Any `GEMINI_API_KEY_<suffix>` (e.g. GEMINI_API_KEY_1, GEMINI_API_KEY_2, GEMINI_API_KEY_EXTRA...)
"""
import os
import re
import time
from typing import Callable, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai.errors import APIError, ClientError, ServerError

load_dotenv()

T = TypeVar("T")

_PLACEHOLDERS = {"", "your_api_key_here", "key1", "key2", "key3"}


def load_api_keys() -> list[str]:
    """Discover all configured Gemini API keys in order, deduplicated, with no fixed limit."""
    keys: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        k = raw.strip()
        if k and k.lower() not in _PLACEHOLDERS and k not in seen:
            seen.add(k)
            keys.append(k)

    multi = os.environ.get("GEMINI_API_KEYS", "")
    if multi:
        for part in re.split(r"[,;\s]+", multi):
            _add(part)

    _add(os.environ.get("GEMINI_API_KEY", ""))

    def _nat_key(name: str):
        return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", name)]

    extra_names = sorted(
        (n for n in os.environ if n.startswith("GEMINI_API_KEY_") and n != "GEMINI_API_KEYS"),
        key=_nat_key,
    )
    for name in extra_names:
        _add(os.environ.get(name, ""))

    return keys


def _mask(key: str) -> str:
    if len(key) <= 10:
        return "***"
    return f"{key[:6]}...{key[-4:]}"


def _is_limit_or_auth_error(err: Exception) -> bool:
    code = getattr(err, "code", None)
    msg = str(err).lower()
    if code in (429, 401, 403):
        return True
    return any(tok in msg for tok in (
        "resource_exhausted", "quota", "rate limit", "rate_limit",
        "too many requests", "api key not valid", "invalid api key",
        "permission denied", "limit exceeded",
    ))


class GeminiKeyPool:
    def __init__(self, keys: list[str] | None = None):
        self.keys = keys if keys is not None else load_api_keys()
        self.index = 0

    def has_keys(self) -> bool:
        return len(self.keys) > 0

    def call(
        self,
        fn: Callable[[genai.Client], T],
        label: str = "Gemini request",
        retries_per_key_503: int = 2,
        api_version: str = "v1alpha",
    ) -> T:
        if not self.keys:
            raise RuntimeError(
                "No Gemini API keys found. Set GEMINI_API_KEYS=k1,k2,... or GEMINI_API_KEY=... in .env"
            )

        total = len(self.keys)
        last_err: Exception | None = None

        for offset in range(total):
            idx = (self.index + offset) % total
            key = self.keys[idx]
            masked = _mask(key)
            client = genai.Client(api_key=key, http_options={"api_version": api_version})

            for attempt in range(1, retries_per_key_503 + 1):
                try:
                    print(f"[INFO] {label} using key #{idx + 1}/{total} ({masked})...")
                    result = fn(client)
                    self.index = idx
                    return result
                except (ClientError, APIError) as e:
                    last_err = e
                    if _is_limit_or_auth_error(e):
                        print(f"[WARN] Key #{idx + 1}/{total} ({masked}) hit limit/auth error. Switching to next key...")
                        break
                    if isinstance(e, ServerError) or getattr(e, "code", None) == 503:
                        if attempt < retries_per_key_503:
                            wait = attempt * 4
                            print(f"[WARN] Model busy (503) on key #{idx + 1}/{total}. Retrying in {wait}s...")
                            time.sleep(wait)
                            continue
                        print(f"[WARN] 503 persists on key #{idx + 1}/{total}. Trying next key...")
                        break
                    raise
                except Exception as e:
                    last_err = e
                    if _is_limit_or_auth_error(e):
                        print(f"[WARN] Key #{idx + 1}/{total} ({masked}) hit limit/auth error. Switching to next key...")
                        break
                    raise

        raise RuntimeError(
            f"All {total} configured Gemini API key(s) failed for '{label}'. Last error: {last_err}"
        )


pool = GeminiKeyPool()
