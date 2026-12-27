import os
import httpx

from app.tools.web.types import FetchResult, SearchResult, WebProviderError

DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
DEEPSEEK_FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
REQUEST_TIMEOUT = 25.0


def check_config() -> str | None:
    """Returns an error reason if DeepSeek credentials are missing, else None."""
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        return "DEEPSEEK_API_KEY is not set"
    return None


def _get_headers() -> dict[str, str]:
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise WebProviderError("DEEPSEEK_API_KEY is not configured.")
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def _extract_error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    except Exception:
        pass
    text = response.text.strip()
    return text[:300] if text else f"HTTP {response.status_code}"


async def search(query: str, count: int) -> list[SearchResult]:
    payload = {
        "type": "text",
        "query": query,
        "count": count,
        "need_content": False,
    }
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.post(
                DEEPSEEK_SEARCH_URL,
                headers=_get_headers(),
                json=payload,
            )
    except httpx.TimeoutException:
        raise WebProviderError("DeepSeek search request timed out.")
    except httpx.HTTPError as e:
        raise WebProviderError(f"DeepSeek search network error: {e}")

    if response.status_code >= 400:
        msg = _extract_error_message(response)
        raise WebProviderError(f"DeepSeek search error ({response.status_code}): {msg}")

    try:
        data = response.json()
        raw_results = data.get("results") or []
    except Exception as e:
        raise WebProviderError(f"DeepSeek search returned invalid JSON: {e}")

    results: list[SearchResult] = []
    for item in raw_results:
        summary = (item.get("summary") or item.get("snippet") or "").strip()
        results.append(
            SearchResult(
                title=str(item.get("title") or "").strip(),
                url=str(item.get("url") or "").strip(),
                summary=summary,
                site_name=item.get("site_name") or None,
                date=item.get("date") or None,
            )
        )
    return results


async def fetch(url: str) -> FetchResult:
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.post(
                DEEPSEEK_FETCH_URL,
                headers=_get_headers(),
                json={"url": url},
            )
    except httpx.TimeoutException:
        raise WebProviderError("DeepSeek fetch request timed out.")
    except httpx.HTTPError as e:
        raise WebProviderError(f"DeepSeek fetch network error: {e}")

    if response.status_code >= 400:
        msg = _extract_error_message(response)
        raise WebProviderError(f"DeepSeek fetch error ({response.status_code}): {msg}")

    try:
        data = response.json()
    except Exception as e:
        raise WebProviderError(f"DeepSeek fetch returned invalid JSON: {e}")

    return FetchResult(
        title=str(data.get("title") or "").strip(),
        content=str(data.get("content") or ""),
    )