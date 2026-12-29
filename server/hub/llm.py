import httpx

from hub.config import get_settings


class LLMUnavailable(Exception):
    pass


class LLMResponseError(Exception):
    pass


def _token_usage(data: dict) -> dict[str, int]:
    usage = data.get("usage") or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    return {
        "prompt_tokens": max(0, prompt),
        "completion_tokens": max(0, completion),
        "total_tokens": max(0, total),
    }


async def complete_chat_detailed(
    messages: list[dict[str, str]],
    *,
    api_key: str | None = None,
    base_url: str | None = None,
) -> tuple[str, dict[str, int]]:
    """Return (assistant content, token usage) from the configured provider."""
    settings = get_settings()
    resolved_key = (api_key or "").strip()
    if not resolved_key and settings.deepseek_api_key is not None:
        resolved_key = settings.deepseek_api_key.get_secret_value()
    if not resolved_key:
        raise LLMUnavailable("DeepSeek API is not configured")
    resolved_base = (base_url or "").strip().rstrip("/") or settings.deepseek_base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {resolved_key}"}
    payload = {"model": settings.deepseek_model, "messages": messages, "stream": False}
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                f"{resolved_base}/chat/completions",
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            content = str(data["choices"][0]["message"]["content"])
            return content, _token_usage(data)
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise LLMResponseError("Model provider request failed") from exc


async def complete_chat(messages: list[dict[str, str]]) -> str:
    content, _usage = await complete_chat_detailed(messages)
    return content
