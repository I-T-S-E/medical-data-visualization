import json
import threading
import time

import pytest

from backend.repositories.analytics_repository import UnsafeQueryError, assert_read_only
from backend.repositories.chat_repository import MemoryChatRepository
from backend.services.chat_tools import ChatToolExecutor
from backend.services.llm_provider import LLMProvider
from backend.services.llm_service import ChatService, ensure_disclaimer


class FakeAnalyticsRepository:
    def query_cases_stats(self, dimension, filters=None, limit=20):
        return {
            "dimension": dimension,
            "rows": [
                {"name": "高血压", "value": 12},
                {"name": "肺炎", "value": 5},
            ],
            "total": 17,
            "filters": filters or {},
            "limit": limit,
        }

    def top_hospitals(self, disease=None, limit=10, filters=None):
        return {
            "rows": [{"name": "北京医院", "value": 9}],
            "total": 9,
            "filters": dict(filters or {}, disease=disease) if disease else (filters or {}),
            "limit": limit,
        }

    def trend_by_month(self, filters=None):
        return {
            "rows": [{"name": "1月", "value": 17, "month": "2000-01"}],
            "total": 17,
            "filters": filters or {},
        }

    def find_similar_cases(self, text, top_k=5, filters=None):
        return {
            "rows": [
                {
                    "id": 1,
                    "disease": "高血压",
                    "gender": "女",
                    "age": "35",
                    "time": "01.09",
                    "hospital": "北京医院",
                    "department": "心内科",
                    "snippet": "血压控制不佳",
                    "score": 4,
                }
            ],
            "keywords": ["血压"],
            "filters": filters or {},
            "total": 1,
        }


class FakeProvider(LLMProvider):
    name = "fake"

    def __init__(self):
        self.round = 0
        self.seen_message_count = 0
        self.last_messages = []

    def is_available(self):
        return True

    def stream(self, messages, tools=None, cancel_event=None, timeout=60):
        self.seen_message_count = len(messages)
        self.last_messages = messages
        if tools and self.round == 0:
            self.round += 1
            yield {
                "type": "tool_calls",
                "toolCalls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "query_cases_stats",
                            "arguments": json.dumps({"dimension": "disease"}),
                        },
                    }
                ],
                "content": "",
                "finishReason": "tool_calls",
            }
            return
        self.round += 1
        yield {"type": "delta", "content": "根据平台数据，"}
        yield {"type": "delta", "content": "高血压病例最多。"}
        yield {
            "type": "done",
            "content": "根据平台数据，高血压病例最多。",
            "finishReason": "stop",
            "usage": {"promptTokens": 10, "completionTokens": 5, "totalTokens": 15, "estimated": False},
        }


def build_service(provider=None):
    return ChatService(
        provider=provider or FakeProvider(),
        repository=MemoryChatRepository(),
        tool_executor=ChatToolExecutor(repository=FakeAnalyticsRepository()),
    )


def test_sql_guard_allows_select_and_blocks_writes():
    assert_read_only("SELECT `type`, COUNT(*) FROM cases GROUP BY `type`")
    assert_read_only("SELECT REPLACE(`time`, '.', '-') FROM cases")
    with pytest.raises(UnsafeQueryError):
        assert_read_only("DELETE FROM cases")
    with pytest.raises(UnsafeQueryError):
        assert_read_only("SELECT * FROM cases; DROP TABLE cases")
    with pytest.raises(UnsafeQueryError):
        assert_read_only("SELECT * FROM chat_sessions")
    with pytest.raises(UnsafeQueryError):
        assert_read_only("SELECT * FROM cases -- comment")


def test_chat_service_tool_flow_and_persistence():
    service = build_service()
    events = []
    result = service.handle_message(
        session_id="s_test_001",
        content="哪些疾病最多？",
        emit=lambda event, payload: events.append((event, payload)),
        context={"disease": "", "gender": "", "dateRange": "recent30"},
        mode="analyst",
        client_id="c1",
    )
    assert result["ok"] is True
    assert "高血压" in result["content"]
    assert any(e == "tool" for e, _ in events)
    assert any(e == "chart" for e, _ in events)
    assert any(e == "done" for e, _ in events)

    messages = service.history("s_test_001")
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[-1]["status"] == "done"
    assert messages[-1]["charts"]


def test_chat_service_general_mode_without_tools():
    service = build_service()
    events = []
    result = service.handle_message(
        session_id="s_test_002",
        content="感冒了怎么办？",
        emit=lambda event, payload: events.append((event, payload)),
        mode="general",
    )
    assert result["ok"] is True
    assert any(e == "delta" for e, _ in events)
    assert any(e == "done" for e, _ in events)


def test_content_review_and_disclaimer():
    service = build_service()
    events = []
    result = service.handle_message(
        session_id="s_test_003",
        content="",
        emit=lambda event, payload: events.append((event, payload)),
    )
    assert result["ok"] is False
    assert events[0][0] == "error"
    assert "医疗免责声明" in ensure_disclaimer("结论")


def test_local_fallback_estimates_usage():
    from backend.services.llm_provider import NullProvider

    service = ChatService(
        provider=NullProvider(),
        repository=MemoryChatRepository(),
        tool_executor=ChatToolExecutor(repository=FakeAnalyticsRepository()),
    )
    events = []
    result = service.handle_message(
        session_id="s_fallback_usage",
        content="哪些疾病最多？",
        emit=lambda event, payload: events.append((event, payload)),
        mode="analyst",
    )
    assert result["ok"] is True
    assert result["usage"]["totalTokens"] > 0
    done = [p for e, p in events if e == "done"][-1]
    assert done["usage"]["estimated"] is True
    assert done["provider"] == "null"


def test_chat_service_keeps_system_prompt_when_history_is_long():
    provider = FakeProvider()
    service = ChatService(
        provider=provider,
        repository=MemoryChatRepository(),
        tool_executor=ChatToolExecutor(repository=FakeAnalyticsRepository()),
    )
    for i in range(20):
        service.repository.add_message(
            {"sessionId": "s_long", "role": "user", "content": "历史问题 {i}".format(i=i), "status": "done"}
        )
        service.repository.add_message(
            {"sessionId": "s_long", "role": "assistant", "content": "历史回答 {i}".format(i=i), "status": "done"}
        )
    service.repository.touch_session("s_long", mode="general")
    service.handle_message(
        session_id="s_long",
        content="新问题",
        emit=lambda event, payload: None,
        mode="general",
    )
    assert provider.last_messages[0]["role"] == "system"
    assert "AI 医疗助手" in provider.last_messages[0]["content"]
    assert len(provider.last_messages) <= 26


def test_memory_repository_session_lifecycle():
    repo = MemoryChatRepository()
    repo.touch_session("s_1", client_id="c1", mode="analyst", context={"disease": "高血压"})
    repo.add_message({"sessionId": "s_1", "role": "user", "content": "hi"})
    assert repo.list_sessions(client_id="c1")[0]["sessionId"] == "s_1"
    sessions = repo.list_sessions(client_id="c1")
    assert sessions[0]["messageCount"] == 1
    assert sessions[0]["lastMessage"] == "hi"
    assert len(repo.list_messages("s_1")) == 1
    repo.update_session("s_1", title="新标题")
    assert repo.get_session("s_1")["title"] == "新标题"
    assert repo.delete_session("s_1") is True
    assert repo.get_session("s_1") is None


class SlowProvider(LLMProvider):
    name = "slow"

    def is_available(self):
        return True

    def stream(self, messages, tools=None, cancel_event=None, timeout=60):
        for _ in range(30):
            if cancel_event is not None and cancel_event.is_set():
                from backend.services.llm_provider import LLMCancelled

                raise LLMCancelled("stopped")
            yield {"type": "delta", "content": "片段"}
            time.sleep(0.03)
        yield {"type": "done", "content": "完成", "usage": {"totalTokens": 1}}


def test_chat_service_stop_marks_message_stopped():
    service = ChatService(
        provider=SlowProvider(),
        repository=MemoryChatRepository(),
        tool_executor=ChatToolExecutor(repository=FakeAnalyticsRepository()),
    )
    cancel = threading.Event()
    events = []
    timer = threading.Timer(0.12, cancel.set)
    timer.start()
    result = service.handle_message(
        session_id="s_stop_001",
        content="生成一段长回答",
        emit=lambda event, payload: events.append((event, payload)),
        cancel_event=cancel,
        mode="general",
    )
    timer.cancel()
    assert result["ok"] is True
    assert result.get("stopped") is True
    assert any(e == "done" and p.get("stopped") is True for e, p in events)
    assert service.history("s_stop_001")[-1]["status"] == "stopped"
