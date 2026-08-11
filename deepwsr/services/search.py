from __future__ import annotations

import asyncio

from deepwsr.clients.deepseek import DeepSeekClient
from deepwsr.clients.wdapm import WdapmClient
from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import SearchMode, SearchResponse, SearchResult


class SearchService:
    """Two-tier search orchestration.

    fast: DeepSeek server-side web_search (synthesized answer).
    deep: WDAPM structured results (Tavily + Exa, interleaved) + DeepSeek synthesis.
    """

    def __init__(
        self,
        deepseek: DeepSeekClient,
        wdapm: WdapmClient | None,
        *,
        deep_max_results: int = 20,
    ) -> None:
        self._deepseek = deepseek
        self._wdapm = wdapm
        self._deep_max_results = deep_max_results

    async def search(
        self,
        query: str,
        *,
        mode: SearchMode,
        num_results: int | None = None,
    ) -> SearchResponse:
        if mode is SearchMode.FAST:
            return await self._fast(query)
        return await self._deep(query, num_results=num_results)

    async def _fast(self, query: str) -> SearchResponse:
        result = await self._deepseek.web_search(query)
        queries = [q for call in result.calls for q in call.queries]
        return SearchResponse(
            query=query,
            mode=SearchMode.FAST,
            answer=result.answer,
            search_queries=queries,
            usage=result.usage,
        )

    async def _deep(self, query: str, *, num_results: int | None) -> SearchResponse:
        if self._wdapm is None:
            raise AppError(
                ErrorCode.WDAPM_UNAVAILABLE,
                "WDAPM is not configured (set WDAPM_URL and WDAPM_API_KEY)",
                retryable=False,
            )
        cap = num_results if num_results is not None else self._deep_max_results
        cap = max(1, min(cap, 100))

        tavily_task = self._wdapm.tavily_search(query, max_results=cap)
        exa_task = self._wdapm.exa_search(query, max_results=cap)
        tavily_results, exa_results = await asyncio.gather(tavily_task, exa_task)

        merged = _interleave(tavily_results, exa_results)[:cap]
        context = "\n\n".join(
            f"[{i}] {r.title}\n{r.url}\n{r.content}" for i, r in enumerate(merged, 1)
        )
        answer = await self._deepseek.synthesize(query, context=context)
        return SearchResponse(query=query, mode=SearchMode.DEEP, answer=answer, results=merged)

    async def aclose(self) -> None:
        await self._deepseek.aclose()
        if self._wdapm is not None:
            await self._wdapm.aclose()


def _interleave(a: list[SearchResult], b: list[SearchResult]) -> list[SearchResult]:
    """Merge two engine result lists alternating by position (diversity)."""
    merged: list[SearchResult] = []
    for i in range(max(len(a), len(b))):
        if i < len(a):
            merged.append(a[i])
        if i < len(b):
            merged.append(b[i])
    return merged
