import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.tools.registry import ToolRegistry
from app.tools.web import deepseek, register_web_tools
import app.tools.web as web_mod


def _make_mock_response(status_code: int = 200, json_data: dict | None = None, text: str = ""):
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.text = text
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError("No JSON")
    return resp


def _patch_httpx_post(response=None, side_effect=None):
    mock_client = AsyncMock()
    if side_effect is not None:
        mock_client.post.side_effect = side_effect
    else:
        mock_client.post.return_value = response

    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_client
    mock_cm.__aexit__.return_value = None
    return patch("app.tools.web.deepseek.httpx.AsyncClient", return_value=mock_cm), mock_client


# --- Registration Tests ---

def test_register_web_tools_disabled_when_env_unset(monkeypatch):
    monkeypatch.delenv("WEB_SEARCH_PROVIDER", raising=False)
    monkeypatch.delenv("WEB_FETCH_PROVIDER", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    reg = ToolRegistry()
    register_web_tools(reg)

    assert reg.list_tools() == []


def test_register_web_tools_warns_on_unknown_provider(monkeypatch, caplog):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "nonexistent")
    monkeypatch.setenv("WEB_FETCH_PROVIDER", "also_fake")

    reg = ToolRegistry()
    with caplog.at_level("WARNING"):
        register_web_tools(reg)

    assert reg.list_tools() == []
    warnings = [r.message for r in caplog.records if r.levelname == "WARNING"]
    assert any("nonexistent" in m for m in warnings)
    assert any("also_fake" in m for m in warnings)


def test_register_web_tools_warns_on_missing_api_key(monkeypatch, caplog):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "deepseek")
    monkeypatch.setenv("WEB_FETCH_PROVIDER", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    reg = ToolRegistry()
    with caplog.at_level("WARNING"):
        register_web_tools(reg)

    assert reg.list_tools() == []
    warnings = [r.message for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 2
    assert all("DEEPSEEK_API_KEY" in m for m in warnings)


def test_register_web_tools_registers_both_when_configured(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "deepseek")
    monkeypatch.setenv("WEB_FETCH_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")

    reg = ToolRegistry()
    register_web_tools(reg)

    names = [t["name"] for t in reg.list_tools()]
    assert names == ["web_search", "web_fetch"]


# --- web_search Tests ---

@pytest.mark.asyncio
async def test_web_search_formats_results_and_sends_expected_payload(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "deepseek")
    monkeypatch.delenv("WEB_FETCH_PROVIDER", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")

    reg = ToolRegistry()
    register_web_tools(reg)

    mock_resp = _make_mock_response(
        200,
        {
            "type": "text",
            "results": [
                {
                    "title": "BOUGH Docs",
                    "url": "https://example.com/bough",
                    "snippet": "Short snippet",
                    "summary": "Detailed model-facing summary of BOUGH.",
                    "site_name": "Example",
                    "date": "2026-06-01T08:00:00+08:00",
                }
            ],
        },
    )
    patcher, mock_client = _patch_httpx_post(response=mock_resp)
    with patcher:
        result = await reg.execute("web_search", json.dumps({"query": "BOUGH", "count": 3}))

    assert result.is_error is False
    assert "1. BOUGH Docs" in result.content
    assert "URL: https://example.com/bough" in result.content
    assert "Source: Example | Date: 2026-06-01T08:00:00+08:00" in result.content
    assert "Detailed model-facing summary of BOUGH." in result.content
    assert result.metadata["provider"] == "deepseek"
    assert result.metadata["result_count"] == 1
    assert "execution_time" in result.metadata["server_metrics"]

    mock_client.post.assert_awaited_once_with(
        deepseek.DEEPSEEK_SEARCH_URL,
        headers={
            "Authorization": "Bearer ds-secret",
            "Content-Type": "application/json",
        },
        json={
            "type": "text",
            "query": "BOUGH",
            "count": 3,
            "need_content": False,
        },
    )


@pytest.mark.asyncio
async def test_web_search_empty_results(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "deepseek")
    monkeypatch.delenv("WEB_FETCH_PROVIDER", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")

    reg = ToolRegistry()
    register_web_tools(reg)

    mock_resp = _make_mock_response(200, {"type": "text", "results": []})
    patcher, _ = _patch_httpx_post(response=mock_resp)
    with patcher:
        result = await reg.execute("web_search", json.dumps({"query": "nothinghere"}))

    assert result.is_error is False
    assert result.content == "No results found."
    assert result.metadata["result_count"] == 0


@pytest.mark.asyncio
async def test_web_search_clamps_count_and_validates_args(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "deepseek")
    monkeypatch.delenv("WEB_FETCH_PROVIDER", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")

    reg = ToolRegistry()
    register_web_tools(reg)

    # Empty query
    res_empty = await reg.execute("web_search", json.dumps({"query": "   "}))
    assert res_empty.is_error is True

    # Bool count rejected
    res_bool = await reg.execute("web_search", json.dumps({"query": "ok", "count": True}))
    assert res_bool.is_error is True

    # Count above MAX_SEARCH_COUNT is clamped
    mock_resp = _make_mock_response(200, {"type": "text", "results": []})
    patcher, mock_client = _patch_httpx_post(response=mock_resp)
    with patcher:
        await reg.execute("web_search", json.dumps({"query": "ok", "count": 999}))

    sent_json = mock_client.post.call_args.kwargs["json"]
    assert sent_json["count"] == web_mod.MAX_SEARCH_COUNT

    # Count <= 0 is clamped to 1
    patcher_low, mock_client_low = _patch_httpx_post(response=mock_resp)
    with patcher_low:
        await reg.execute("web_search", json.dumps({"query": "ok", "count": 0}))

    assert mock_client_low.post.call_args.kwargs["json"]["count"] == 1


@pytest.mark.asyncio
async def test_web_search_handles_api_and_network_errors(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "deepseek")
    monkeypatch.delenv("WEB_FETCH_PROVIDER", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")

    reg = ToolRegistry()
    register_web_tools(reg)

    err_resp = _make_mock_response(
        429,
        {"error": {"message": "QPS limit exceeded", "type": "rate_limit_error"}},
    )
    patcher, _ = _patch_httpx_post(response=err_resp)
    with patcher:
        res = await reg.execute("web_search", json.dumps({"query": "test"}))

    assert res.is_error is True
    assert "429" in res.content
    assert "QPS limit exceeded" in res.content
    assert "ds-secret" not in res.content

    patcher_timeout, _ = _patch_httpx_post(side_effect=httpx.TimeoutException("timed out"))
    with patcher_timeout:
        res_timeout = await reg.execute("web_search", json.dumps({"query": "test"}))

    assert res_timeout.is_error is True
    assert "timed out" in res_timeout.content

    # Non-JSON plain-text error body (e.g. proxy 502)
    plain_resp = _make_mock_response(502, json_data=None, text="Bad Gateway")
    patcher_502, _ = _patch_httpx_post(response=plain_resp)
    with patcher_502:
        res_502 = await reg.execute("web_search", json.dumps({"query": "test"}))

    assert res_502.is_error is True
    assert "502" in res_502.content
    assert "Bad Gateway" in res_502.content


# --- web_fetch Tests ---

@pytest.mark.asyncio
async def test_web_fetch_returns_markdown_and_truncates(monkeypatch):
    monkeypatch.delenv("WEB_SEARCH_PROVIDER", raising=False)
    monkeypatch.setenv("WEB_FETCH_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")
    monkeypatch.setattr(web_mod, "MAX_FETCH_CHARS", 20)

    reg = ToolRegistry()
    register_web_tools(reg)

    mock_resp = _make_mock_response(
        200,
        {"title": "Example Page", "content": "A" * 50},
    )
    patcher, mock_client = _patch_httpx_post(response=mock_resp)
    with patcher:
        result = await reg.execute("web_fetch", json.dumps({"url": "https://example.com/page"}))

    assert result.is_error is False
    assert "Title: Example Page" in result.content
    assert "URL: https://example.com/page" in result.content
    assert "A" * 20 in result.content
    assert "Content truncated at 20 characters; original length: 50 characters" in result.content
    assert result.metadata["provider"] == "deepseek"
    assert result.metadata["char_count"] == 50
    assert result.metadata["truncated"] is True

    mock_client.post.assert_awaited_once_with(
        deepseek.DEEPSEEK_FETCH_URL,
        headers={
            "Authorization": "Bearer ds-secret",
            "Content-Type": "application/json",
        },
        json={"url": "https://example.com/page"},
    )

@pytest.mark.asyncio
async def test_web_fetch_untruncated_and_empty_title(monkeypatch):
    monkeypatch.delenv("WEB_SEARCH_PROVIDER", raising=False)
    monkeypatch.setenv("WEB_FETCH_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")

    reg = ToolRegistry()
    register_web_tools(reg)

    mock_resp = _make_mock_response(200, {"title": "", "content": "Hello markdown."})
    patcher, _ = _patch_httpx_post(response=mock_resp)
    with patcher:
        result = await reg.execute("web_fetch", json.dumps({"url": "https://example.com/plain"}))

    assert result.is_error is False
    assert "Title:" not in result.content
    assert "URL: https://example.com/plain" in result.content
    assert "Hello markdown." in result.content
    assert "truncated" not in result.content.lower()
    assert result.metadata["truncated"] is False
    assert result.metadata["char_count"] == len("Hello markdown.")


@pytest.mark.asyncio
async def test_web_fetch_validates_url_and_handles_errors(monkeypatch):
    monkeypatch.delenv("WEB_SEARCH_PROVIDER", raising=False)
    monkeypatch.setenv("WEB_FETCH_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret")
    monkeypatch.setattr(web_mod, "MAX_URL_LENGTH", 30)

    reg = ToolRegistry()
    register_web_tools(reg)

    bad_scheme = await reg.execute("web_fetch", json.dumps({"url": "file:///etc/passwd"}))
    assert bad_scheme.is_error is True

    too_long = await reg.execute("web_fetch", json.dumps({"url": "https://example.com/" + "x" * 20}))
    assert too_long.is_error is True

    err_resp = _make_mock_response(
        404,
        {"error": {"message": "failed to fetch URL", "type": "not_found_error"}},
    )
    patcher, _ = _patch_httpx_post(response=err_resp)
    with patcher:
        res_404 = await reg.execute("web_fetch", json.dumps({"url": "https://example.com/404"}))

    assert res_404.is_error is True
    assert "404" in res_404.content
    assert "failed to fetch URL" in res_404.content

    patcher_timeout, _ = _patch_httpx_post(side_effect=httpx.TimeoutException("timed out"))
    with patcher_timeout:
        res_timeout = await reg.execute("web_fetch", json.dumps({"url": "https://example.com/slow"}))

    assert res_timeout.is_error is True
    assert "timed out" in res_timeout.content