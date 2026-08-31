from __future__ import annotations

import asyncio

from deepwsr.clients.deepseek import Citation as ClientCitation
from deepwsr.clients.deepseek import DeepSeekClient
from deepwsr.clients.wdapm import WdapmClient
from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import Citation, SearchMode, SearchResponse, SearchResult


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
            citations=[Citation(url=c.url, title=c.title) for c in result.citations],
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

        fast_task = self._deepseek.web_search(query)
        tavily_task = self._wdapm.tavily_search(query, max_results=cap)
        exa_task = self._wdapm.exa_search(query, max_results=cap)
        fast, tavily_results, exa_results = await asyncio.gather(fast_task, tavily_task, exa_task)

        merged = _interleave(tavily_results, exa_results)[:cap]
        context = _deep_context(
            fast_answer=fast.answer,
            fast_citations=fast.citations,
            results=merged,
        )
        final = await self._deepseek.synthesize(query, context=context, force_search=True)

        citations = _dedupe_citations(
            [Citation(url=c.url, title=c.title) for c in [*fast.citations, *final.citations]]
        )
        search_queries = [q for call in [*fast.calls, *final.calls] for q in call.queries]
        return SearchResponse(
            query=query,
            mode=SearchMode.DEEP,
            answer=final.answer,
            results=merged,
            search_queries=search_queries,
            usage={"fast": fast.usage, "synthesize": final.usage},
            citations=citations,
        )

    async def aclose(self) -> None:
        await self._deepseek.aclose()
        if self._wdapm is not None:
            await self._wdapm.aclose()


def _deep_context(
    *,
    fast_answer: str,
    fast_citations: list[ClientCitation],
    results: list[SearchResult],
) -> str:
    """Render the synthesis context: first-round DeepSeek answer/citations,
    then numbered WDAPM results (indices match the returned ``results`` list)."""
    parts: list[str] = []
    if fast_answer:
        parts.append(f"第一轮 DeepSeek 搜索回答：\n{fast_answer}")
    if fast_citations:
        lines = [f"- {c.title or c.url}: {c.url}" for c in fast_citations]
        parts.append("第一轮引用来源：\n" + "\n".join(lines))
    if results:
        parts.append(
            "\n\n".join(f"[{i}] {r.title}\n{r.url}\n{r.content}" for i, r in enumerate(results, 1))
        )
    return "\n\n".join(parts)


def _dedupe_citations(citations: list[Citation]) -> list[Citation]:
    seen: set[str] = set()
    unique: list[Citation] = []
    for citation in citations:
        if citation.url in seen:
            continue
        seen.add(citation.url)
        unique.append(citation)
    return unique


def _interleave(a: list[SearchResult], b: list[SearchResult]) -> list[SearchResult]:
    """Merge two engine result lists alternating by position (diversity)."""
    merged: list[SearchResult] = []
    for i in range(max(len(a), len(b))):
        if i < len(a):
            merged.append(a[i])
        if i < len(b):
            merged.append(b[i])
    return merged
