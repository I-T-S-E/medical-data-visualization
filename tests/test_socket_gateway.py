import json

from backend.realtime import socket_gateway as gateway
from backend.repositories.chat_repository import MemoryChatRepository
from backend.services.chat_tools import ChatToolExecutor
from backend.services.llm_provider import LLMProvider
from backend.services.llm_service import ChatService


class FakeAnalyticsRepository:
    def query_cases_stats(self, dimension, filters=None, limit=20):
        return {
            "dimension": dimension,
            "rows": [{"name": "高血压", "value": 12}],
            "total": 12,
            "filters": filters or {},
            "limit": limit,
        }

    def top_hospitals(self, disease=None, limit=10, filters=None):
        return {"rows": [{"name": "北京医院", "value": 9}], "total": 9, "filters": filters or {}}

    def trend_by_month(self, filters=None):
        return {"rows": [{"name": "1月", "value": 12, "month": "2000-01"}], "total": 12, "filters": filters or {}}

    def find_similar_cases(self, text, top_k=5, filters=None):
        return {"rows": [], "keywords": ["血压"], "filters": filters or {}, "total": 0}


class GatewayFakeProvider(LLMProvider):
    name = "gateway-fake"

    def __init__(self):
        self.round = 0

    def is_available(self):
        return True

    def stream(self, messages, tools=None, cancel_event=None, timeout=60):
        if tools and self.round == 0:
            self.round += 1
            yield {
                "type": "tool_calls",
                "toolCalls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "query_cases_stats", "arguments": json.dumps({"dimension": "disease"})},
                    }
                ],
                "content": "",
            }
            return
        self.round += 1
        yield {"type": "delta", "content": "高血压最多。"}
        yield {"type": "done", "content": "高血压最多。", "usage": {"totalTokens": 3}, "finishReason": "stop"}


def make_service():
    return ChatService(
        provider=GatewayFakeProvider(),
        repository=MemoryChatRepository(),
        tool_executor=ChatToolExecutor(repository=FakeAnalyticsRepository()),
    )


def test_gateway_join_message_stream_and_chart():
    gateway.set_chat_service(make_service())
    client = gateway.socketio.test_client(gateway.app, namespace="/ws/chat")
    received = client.get_received("/ws/chat")
    assert any(item["name"] == "connected" for item in received)

    client.emit("join", {"sessionId": "s_gateway_01", "mode": "analyst", "context": {"disease": "高血压"}}, namespace="/ws/chat")
    joined = client.get_received("/ws/chat")
    assert any(item["name"] == "session" for item in joined)
    session_payload = [item["args"][0] for item in joined if item["name"] == "session"][0]
    assert session_payload["session"]["sessionId"] == "s_gateway_01"

    client.emit("message", {"sessionId": "s_gateway_01", "content": "哪些疾病最多？"}, namespace="/ws/chat")
    events = client.get_received("/ws/chat")
    names = [item["name"] for item in events]
    assert "delta" in names
    assert "tool" in names
    assert "chart" in names
    assert "done" in names

    client.emit("join", {"sessionId": "s_gateway_01", "mode": "analyst"}, namespace="/ws/chat")
    replay = client.get_received("/ws/chat")
    replay_payload = [item["args"][0] for item in replay if item["name"] == "session"][0]
    assert len(replay_payload["messages"]) == 2
    assert replay_payload["messages"][1]["status"] == "done"
    client.disconnect("/ws/chat")


def test_gateway_marks_stale_streaming_message_interrupted_on_join():
    service = make_service()
    gateway.set_chat_service(service)
    service.repository.touch_session("s_gateway_stale", mode="analyst")
    service.repository.add_message(
        {
            "messageId": "m_stale_001",
            "sessionId": "s_gateway_stale",
            "role": "assistant",
            "content": "已经生成了一半",
            "status": "streaming",
        }
    )
    client = gateway.socketio.test_client(gateway.app, namespace="/ws/chat")
    client.get_received("/ws/chat")
    client.emit("join", {"sessionId": "s_gateway_stale", "mode": "analyst"}, namespace="/ws/chat")
    joined = client.get_received("/ws/chat")
    payload = [item["args"][0] for item in joined if item["name"] == "session"][0]
    assert payload["messages"][0]["status"] == "interrupted"
    assert payload["pending"][0]["messageId"] == "m_stale_001"
    client.disconnect("/ws/chat")


def test_gateway_rest_health_and_sessions():
    gateway.set_chat_service(make_service())
    http = gateway.app.test_client()
    health = http.get("/api/chat/health")
    assert health.status_code == 200
    assert health.get_json()["data"]["llmAvailable"] is True

    created = http.post("/api/chat/sessions", json={"clientId": "c_gateway", "mode": "analyst", "title": "测试"})
    assert created.status_code == 200
    session_id = created.get_json()["data"]["sessionId"]

    listing = http.get("/api/chat/sessions?clientId=c_gateway")
    assert listing.status_code == 200
    assert any(s["sessionId"] == session_id for s in listing.get_json()["data"])

    detail = http.get("/api/chat/sessions/{sid}".format(sid=session_id))
    assert detail.status_code == 200
    assert detail.get_json()["data"]["session"]["sessionId"] == session_id

    deleted = http.delete("/api/chat/sessions/{sid}".format(sid=session_id))
    assert deleted.status_code == 200
