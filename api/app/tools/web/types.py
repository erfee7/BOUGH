from dataclasses import dataclass


class WebProviderError(Exception):
    """Raised by a web search/fetch adapter on HTTP, API, or network failures."""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    summary: str
    site_name: str | None = None
    date: str | None = None


@dataclass(frozen=True)
class FetchResult:
    title: str
    content: str