import pytest

from deepwsr.clients.deepseek import Citation, WebSearchCall, WebSearchResponse
from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import SearchMode, SearchResult
from deepwsr.services.search import SearchService, _interleave


class FakeDeepSeek:
    def __init__(self) -> None:
        self.web_search_calls: list[str] = []
        self.synthesize_calls: list[tuple[str, str, bool]] = []

    async def web_search(self, query: str, **_: object) -> WebSearchResponse:
        self.web_search_calls.append(query)
        return WebSearchResponse(
            query=query,
            answer=f"fast answer: {query}",
            calls=[
                WebSearchCall(status="completed", queries=["q1", "q2"]),
                WebSearchCall(status="failed"),
            ],
            usage={"input_tokens": 10},
        )

    async def synthesize(
        self, query: str, *, context: str, force_search: bool = False
    ) -> WebSearchResponse:
        self.synthesize_calls.append((query, context, force_search))
        return WebSearchResponse(
            query=query,
            answer=f"deep answer: {query}",
            calls=[WebSearchCall(status="completed", queries=["q3"])],
            citations=[Citation(url="https://example.com/final", title="final")],
            usage={"input_tokens": 20},
        )

    async def aclose(self) -> None:
        pass


class FakeWdapm:
    def __init__(self, tavily: list[SearchResult], exa: list[SearchResult]) -> None:
        self._tavily = tavily
        self._exa = exa
        self.tavily_requests: list[int] = []
        self.exa_requests: list[int] = []

    async def tavily_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        self.tavily_requests.append(max_results)
        return self._tavily

    async def exa_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        self.exa_requests.append(max_results)
        return self._exa

    async def aclose(self) -> None:
        pass


def _result(i: int, engine: str) -> SearchResult:
    return SearchResult(
        title=f"{engine[:1]}{i}", url=f"https://example.com/{i}", content=f"c{i}", engine=engine
    )


@pytest.mark.asyncio
async def test_fast_mode_uses_web_search_and_maps_answer() -> None:
    deepseek = FakeDeepSeek()
    service = SearchService(deepseek, None)  # type: ignore[arg-type]

    response = await service.search("question", mode=SearchMode.FAST)

    assert deepseek.web_search_calls == ["question"]
    assert response.mode is SearchMode.FAST
    assert response.answer == "fast answer: question"
    assert response.search_queries == ["q1", "q2"]
    assert response.results == []
    assert response.usage == {"input_tokens": 10}


@pytest.mark.asyncio
async def test_deep_mode_gathers_engines_interleaves_and_synthesizes() -> None:
    deepseek = FakeDeepSeek()
    tavily = [_result(1, "tavily"), _result(3, "tavily")]
    exa = [_result(2, "exa"), _result(4, "exa")]
    wdapm = FakeWdapm(tavily, exa)
    service = SearchService(deepseek, wdapm)  # type: ignore[arg-type]

    response = await service.search("question", mode=SearchMode.DEEP, num_results=3)

    assert deepseek.web_search_calls == ["question"]
    assert wdapm.tavily_requests == [3]
    assert wdapm.exa_requests == [3]
    # interleave: t1, e2, t3 — capped at 3
    assert [r.title for r in response.results] == ["t1", "e2", "t3"]
    # a fast round runs first, then forced-search synthesis
    query, context, force_search = deepseek.synthesize_calls[0]
    assert query == "question"
    assert force_search is True
    # synthesis context carries the fast answer before numbered WDAPM results
    assert "fast answer: question" in context
    assert context.index("[1] t1") < context.index("[2] e2") < context.index("[3] t3")
    assert response.answer == "deep answer: question"
    assert response.mode is SearchMode.DEEP
    assert response.search_queries == ["q1", "q2", "q3"]
    assert response.usage == {"fast": {"input_tokens": 10}, "synthesize": {"input_tokens": 20}}
    assert [c.url for c in response.citations] == ["https://example.com/final"]


@pytest.mark.asyncio
async def test_deep_mode_default_cap_and_num_results_clamping() -> None:
    deepseek = FakeDeepSeek()
    wdapm = FakeWdapm([_result(1, "tavily")], [_result(2, "exa")])
    service = SearchService(deepseek, wdapm, deep_max_results=20)  # type: ignore[arg-type]

    await service.search("q", mode=SearchMode.DEEP)
    assert wdapm.tavily_requests == [20]

    await service.search("q", mode=SearchMode.DEEP, num_results=500)
    assert wdapm.tavily_requests == [20, 100]


@pytest.mark.asyncio
async def test_deep_mode_without_wdapm_raises() -> None:
    service = SearchService(FakeDeepSeek(), None)  # type: ignore[arg-type]

    with pytest.raises(AppError) as excinfo:
        await service.search("q", mode=SearchMode.DEEP)

    assert excinfo.value.code is ErrorCode.WDAPM_UNAVAILABLE
    assert not excinfo.value.retryable


def test_interleave_handles_uneven_lists() -> None:
    a = [_result(1, "a"), _result(2, "a"), _result(3, "a")]
    b = [_result(4, "b")]

    merged = _interleave(a, b)

    assert [r.title for r in merged] == ["a1", "b4", "a2", "a3"]


def test_interleave_empty() -> None:
    assert _interleave([], []) == []
