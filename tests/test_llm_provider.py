from types import SimpleNamespace

from backend.services.llm_provider import DeepSeekProvider, LLMUnavailable


class FakeStream:
    def __init__(self, chunks):
        self.chunks = chunks

    def __iter__(self):
        return iter(self.chunks)


def _chunk(content=None, tool_calls=None, finish=None, usage=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(delta=delta, finish_reason=finish)
    return SimpleNamespace(choices=[choice], usage=usage)


def _tool_fragment(index, id=None, name=None, arguments=None):
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=id, function=function)


class FakeCompletions:
    def __init__(self, chunks):
        self.chunks = chunks
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return FakeStream(self.chunks)


class FakeClient:
    def __init__(self, chunks):
        self.chat = SimpleNamespace(completions=FakeCompletions(chunks))


def test_deepseek_provider_streams_content_and_usage():
    usage = SimpleNamespace(prompt_tokens=5, completion_tokens=3, total_tokens=8)
    chunks = [
        _chunk(content="你"),
        _chunk(content="好"),
        _chunk(finish="stop", usage=usage),
    ]
    provider = DeepSeekProvider(api_key="sk-test", base_url="http://fake", model="m")
    provider._client = FakeClient(chunks)
    events = list(provider.stream([{"role": "user", "content": "hi"}]))
    assert [e["content"] for e in events if e["type"] == "delta"] == ["你", "好"]
    done = [e for e in events if e["type"] == "done"][0]
    assert done["usage"]["totalTokens"] == 8
    assert done["usage"]["estimated"] is False


def test_deepseek_provider_accumulates_tool_call_fragments():
    chunks = [
        _chunk(tool_calls=[_tool_fragment(0, id="call_1", name="query_cases_", arguments='{"dimen')]),
        _chunk(tool_calls=[_tool_fragment(0, name="stats", arguments='sion":"disease"}')]),
        _chunk(finish="tool_calls"),
    ]
    provider = DeepSeekProvider(api_key="sk-test", base_url="http://fake", model="m")
    provider._client = FakeClient(chunks)
    events = list(provider.stream([{"role": "user", "content": "hi"}], tools=[{"type": "function"}]))
    tool_event = [e for e in events if e["type"] == "tool_calls"][0]
    assert tool_event["toolCalls"][0]["function"]["name"] == "query_cases_stats"
    assert tool_event["toolCalls"][0]["function"]["arguments"] == '{"dimension":"disease"}'
    assert tool_event["toolCalls"][0]["id"] == "call_1"


def test_deepseek_provider_rejects_placeholder_key():
    provider = DeepSeekProvider(api_key="your-deepseek-api-key-here")
    assert provider.is_available() is False
    try:
        list(provider.stream([]))
        assert False, "should raise"
    except LLMUnavailable:
        pass
