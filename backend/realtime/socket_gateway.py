"""统一实时网关：承载 /ws/chat 与 /ws/data 两个 Socket.IO namespace。

端口默认 5001。``websocket_chat.py`` 仅作为启动适配层调用本模块。

/ws/chat 协议：
  C→S join     {sessionId, clientId?, mode?, context?}
  C→S message  {sessionId, content, context?}
  C→S stop     {sessionId, messageId?}
  C→S ping     {}
  S→C connected / session / delta / tool / chart / done / error / pong
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_socketio import SocketIO, emit, join_room

from dotenv import load_dotenv

load_dotenv()

from backend.realtime.rate_limit import SlidingWindowRateLimiter
from backend.services.llm_service import ChatService, DISCLAIMER

logger = logging.getLogger("socket_gateway")

NS_CHAT = "/ws/chat"
NS_DATA = "/ws/data"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

INTERNAL_TOKEN = os.getenv("INTERNAL_TOKEN", "dev-internal-token")
_raw_origins = os.getenv("WS_CORS_ORIGINS", "*").strip()
CORS_ORIGINS = (
    "*"
    if _raw_origins == "*"
    else [item.strip() for item in _raw_origins.split(",") if item.strip()]
)
MAX_ACTIVE_RUNS = int(os.getenv("CHAT_MAX_ACTIVE_RUNS", "50"))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "dev-secret-key-change-me")
CORS(app, resources={r"/*": {"origins": CORS_ORIGINS}})
socketio = SocketIO(
    app,
    cors_allowed_origins=CORS_ORIGINS,
    async_mode="threading",
    ping_interval=int(os.getenv("WS_PING_INTERVAL", "25")),
    ping_timeout=int(os.getenv("WS_PING_TIMEOUT", "20")),
    logger=False,
    engineio_logger=False,
)

_chat_service: Optional[ChatService] = None
_service_lock = threading.Lock()
_active_runs: Dict[str, Dict[str, Any]] = {}
_active_lock = threading.Lock()
_scheduler = None

ip_limiter = SlidingWindowRateLimiter(
    int(os.getenv("CHAT_RATE_LIMIT_IP", "40")),
    int(os.getenv("CHAT_RATE_WINDOW_SECONDS", "60")),
)
session_limiter = SlidingWindowRateLimiter(
    int(os.getenv("CHAT_RATE_LIMIT_SESSION", "15")),
    int(os.getenv("CHAT_RATE_WINDOW_SECONDS", "60")),
)


def get_chat_service() -> ChatService:
    global _chat_service
    if _chat_service is None:
        with _service_lock:
            if _chat_service is None:
                _chat_service = ChatService()
    return _chat_service


def set_chat_service(service: ChatService) -> None:
    """测试/嵌入式场景注入自定义服务。"""
    global _chat_service
    _chat_service = service


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _payload(data: Any) -> Dict[str, Any]:
    if isinstance(data, dict):
        return data
    if isinstance(data, str):
        try:
            parsed = json.loads(data)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _session_id(data: Dict[str, Any]) -> str:
    value = str(data.get("sessionId") or data.get("session_id") or "").strip()
    if SESSION_ID_RE.match(value):
        return value
    return "s_" + uuid.uuid4().hex


def _client_id(data: Dict[str, Any]) -> Optional[str]:
    value = str(data.get("clientId") or data.get("client_id") or "").strip()
    return value[:64] if value else None


def _client_ip() -> str:
    if os.getenv("TRUST_PROXY", "false").lower() in ("1", "true", "yes"):
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def _room(session_id: str) -> str:
    return "session:{sid}".format(sid=session_id)


def _emit_session(session_id: str, event: str, payload: Dict[str, Any]) -> None:
    socketio.emit(event, payload, namespace=NS_CHAT, to=_room(session_id))


def _ensure_joined(session_id: str) -> None:
    try:
        join_room(_room(session_id), namespace=NS_CHAT)
    except Exception:
        # 某些测试客户端没有 request.sid 上下文
        pass


# =====================================================================
# /ws/chat
# =====================================================================
@socketio.on("connect", namespace=NS_CHAT)
def chat_connect():
    logger.info("[ws/chat] connect sid=%s ip=%s", request.sid, _client_ip())
    emit(
        "connected",
        {
            "namespace": NS_CHAT,
            "sid": request.sid,
            "serverTime": _now(),
            "protocol": 1,
            "capabilities": ["stream", "tools", "charts", "persistence", "stop", "resume"],
            "disclaimer": DISCLAIMER,
        },
    )


@socketio.on("join", namespace=NS_CHAT)
def chat_join(data):
    data = _payload(data)
    session_id = _session_id(data)
    mode = "analyst" if data.get("mode") == "analyst" else "general"
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    _ensure_joined(session_id)
    service = get_chat_service()
    try:
        result = service.join_session(
            session_id=session_id,
            client_id=_client_id(data),
            mode=mode,
            context=context,
        )
        messages = result["messages"]
        active = session_id in _active_runs
        pending = []
        for message in messages:
            if message.get("status") == "streaming":
                if not active:
                    service.repository.update_message(message["messageId"], status="interrupted")
                    message["status"] = "interrupted"
                pending.append(message)
        logger.info("[ws/chat] join session=%s mode=%s messages=%s", session_id, mode, len(messages))
        emit(
            "session",
            {
                "session": result["session"],
                "messages": messages,
                "pending": pending,
                "active": active,
                "serverTime": _now(),
            },
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("join 失败")
        emit("error", {"code": "JOIN_FAILED", "message": "会话加载失败：{e}".format(e=str(exc)[:200])})


@socketio.on("message", namespace=NS_CHAT)
def chat_message(data):
    data = _payload(data)
    session_id = _session_id(data)
    content = str(data.get("content") or "").strip()
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    client_id = _client_id(data)
    ip = _client_ip()
    service = get_chat_service()
    session = service.get_session(session_id)
    if data.get("mode"):
        mode = "analyst" if data.get("mode") == "analyst" else "general"
    elif session:
        mode = "analyst" if session.get("mode") == "analyst" else "general"
    else:
        mode = "general"

    if not ip_limiter.allow("ip:" + ip):
        emit("error", {"code": "RATE_LIMITED", "message": "请求过于频繁，请稍后再试", "retryAfter": ip_limiter.retry_after("ip:" + ip)})
        return
    if not session_limiter.allow("session:" + session_id):
        emit(
            "error",
            {
                "code": "RATE_LIMITED",
                "message": "当前会话发送过于频繁，请稍后再试",
                "retryAfter": session_limiter.retry_after("session:" + session_id),
            },
        )
        return

    with _active_lock:
        if len(_active_runs) >= MAX_ACTIVE_RUNS:
            emit("error", {"code": "SERVER_BUSY", "message": "服务繁忙，请稍后重试"})
            return
        if session_id in _active_runs:
            emit("error", {"code": "SESSION_BUSY", "message": "当前会话正在生成，请先停止或等待完成"})
            return
        cancel_event = threading.Event()
        _active_runs[session_id] = {
            "cancel": cancel_event,
            "sid": request.sid,
            "startedAt": time.time(),
            "mode": mode,
        }

    _ensure_joined(session_id)

    def emit_event(event: str, payload: Dict[str, Any]) -> None:
        payload = dict(payload or {})
        payload.setdefault("sessionId", session_id)
        _emit_session(session_id, event, payload)

    try:
        logger.info("[ws/chat] message session=%s mode=%s chars=%s", session_id, mode, len(content))
        service.handle_message(
            session_id=session_id,
            content=content,
            emit=emit_event,
            cancel_event=cancel_event,
            context=context,
            mode=mode,
            client_id=client_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("消息处理失败")
        emit_event("error", {"code": "CHAT_FAILED", "message": "消息处理失败，请稍后重试", "detail": str(exc)[:200]})
    finally:
        with _active_lock:
            _active_runs.pop(session_id, None)


@socketio.on("stop", namespace=NS_CHAT)
def chat_stop(data):
    data = _payload(data)
    session_id = _session_id(data)
    run = _active_runs.get(session_id)
    if not run:
        emit("error", {"code": "NOT_GENERATING", "message": "当前没有正在生成的消息", "recoverable": True})
        return
    run["cancel"].set()
    logger.info("[ws/chat] stop session=%s", session_id)
    emit("pong", {"type": "stopping", "sessionId": session_id, "serverTime": _now()})


@socketio.on("ping", namespace=NS_CHAT)
def chat_ping(data=None):
    emit("pong", {"serverTime": _now(), "echo": _payload(data)})


@socketio.on("disconnect", namespace=NS_CHAT)
def chat_disconnect():
    logger.info("[ws/chat] disconnect sid=%s", request.sid)


# =====================================================================
# /ws/data：保留原有数据更新推送
# =====================================================================
@socketio.on("connect", namespace=NS_DATA)
def data_connect():
    logger.info("[ws/data] connect sid=%s", request.sid)
    emit("connected", {"namespace": NS_DATA, "sid": request.sid, "serverTime": _now()})


@socketio.on("join", namespace=NS_DATA)
def data_join(data):
    data = _payload(data)
    room = str(data.get("room") or "data")
    join_room(room, namespace=NS_DATA)
    emit("subscribed", {"sid": request.sid, "room": room, "serverTime": _now()})


@socketio.on("ping", namespace=NS_DATA)
def data_ping(data=None):
    emit("pong", {"time": _now()})


@socketio.on("disconnect", namespace=NS_DATA)
def data_disconnect():
    logger.info("[ws/data] disconnect sid=%s", request.sid)


# =====================================================================
# HTTP：内部推送 + 会话恢复 REST
# =====================================================================
@app.route("/internal/publish", methods=["POST"])
def internal_publish():
    token = os.getenv("INTERNAL_TOKEN", "dev-internal-token")
    if request.headers.get("X-Internal-Token") != token:
        return jsonify({"message": "forbidden", "code": 401, "data": {}}), 401
    payload = request.get_json(force=True, silent=True) or {}
    # payload 可携带 event 指定事件名（任务6：model.trained 用于模型中心刷新）
    event_name = payload.pop("event", None) or "data.updated"
    socketio.emit(event_name, payload, namespace=NS_DATA)
    logger.info("[ws/data] broadcast %s: %s", event_name, payload)
    return jsonify({"message": "success", "code": 200, "data": payload})


@app.route("/api/chat/health", methods=["GET"])
def chat_health():
    service = get_chat_service()
    provider = service.provider
    return jsonify(
        {
            "message": "success",
            "code": 200,
            "data": {
                "status": "ok",
                "serverTime": _now(),
                "provider": provider.name,
                "model": getattr(provider, "model", None),
                "llmAvailable": bool(provider.is_available()),
                "repository": type(service.repository).__name__,
                "repositoryHealthy": (
                    bool(service.repository.healthcheck())
                    if hasattr(service.repository, "healthcheck")
                    else None
                ),
                "retentionDays": getattr(service.repository, "retention_days", None),
                "activeRuns": len(_active_runs),
                "schedulerRunning": bool(_scheduler and _scheduler.running),
                "protocol": 1,
            },
        }
    )


@app.route("/api/chat/sessions", methods=["GET"])
def list_chat_sessions():
    service = get_chat_service()
    client_id = request.args.get("clientId")
    mode = request.args.get("mode")
    try:
        limit = int(request.args.get("limit", 50))
    except ValueError:
        limit = 50
    sessions = service.list_sessions(client_id=client_id, mode=mode, limit=limit)
    return jsonify({"message": "success", "code": 200, "data": sessions})


@app.route("/api/chat/sessions", methods=["POST"])
def create_chat_session():
    service = get_chat_service()
    body = request.get_json(force=True, silent=True) or {}
    session_id = _session_id(body)
    result = service.join_session(
        session_id=session_id,
        client_id=body.get("clientId"),
        mode=body.get("mode") or "general",
        context=body.get("context") or {},
        title=body.get("title"),
    )
    return jsonify({"message": "success", "code": 200, "data": result["session"]})


@app.route("/api/chat/sessions/<session_id>", methods=["GET"])
def get_chat_session(session_id):
    service = get_chat_service()
    session = service.get_session(session_id)
    if not session:
        return jsonify({"message": "not_found", "code": 404, "data": {}}), 404
    messages = service.history(session_id, limit=200)
    pending = [m for m in messages if m.get("status") == "streaming"]
    return jsonify(
        {
            "message": "success",
            "code": 200,
            "data": {
                "session": session,
                "messages": messages,
                "pending": pending,
                "active": session_id in _active_runs,
            },
        }
    )


@app.route("/api/chat/sessions/<session_id>", methods=["PATCH"])
def update_chat_session(session_id):
    service = get_chat_service()
    if not service.get_session(session_id):
        return jsonify({"message": "not_found", "code": 404, "data": {}}), 404
    body = request.get_json(force=True, silent=True) or {}
    session = service.update_session(
        session_id,
        title=body.get("title"),
        context=body.get("context"),
    )
    return jsonify({"message": "success", "code": 200, "data": session})


@app.route("/api/chat/sessions/<session_id>", methods=["DELETE"])
def delete_chat_session(session_id):
    service = get_chat_service()
    deleted = service.delete_session(session_id)
    if not deleted:
        return jsonify({"message": "not_found", "code": 404, "data": {}}), 404
    return jsonify({"message": "success", "code": 200, "data": {"sessionId": session_id}})


# =====================================================================
# 定时清理：APScheduler
# =====================================================================
def start_cleanup_scheduler():
    global _scheduler
    if os.getenv("CHAT_SCHEDULER_ENABLED", "true").lower() in ("0", "false", "no"):
        logger.info("对话清理调度器已禁用")
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.interval import IntervalTrigger

        _scheduler = BackgroundScheduler(timezone=os.getenv("TZ", "Asia/Shanghai"))
        _scheduler.add_job(
            _cleanup_job,
            trigger=IntervalTrigger(hours=6),
            id="chat-cleanup",
            replace_existing=True,
            max_instances=1,
            next_run_time=datetime.now(),
            coalesce=True,
        )
        _scheduler.start()
        atexit.register(stop_cleanup_scheduler)
        logger.info("对话清理调度器已启动（每 6 小时，保留 30 天）")
        return _scheduler
    except Exception as exc:  # noqa: BLE001
        logger.warning("启动对话清理调度器失败: %s", exc)
        return None


def stop_cleanup_scheduler():
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:
            pass
    _scheduler = None


def _cleanup_job():
    try:
        removed = get_chat_service().cleanup()
        ip_limiter.cleanup()
        session_limiter.cleanup()
        logger.info("对话清理完成，删除过期会话 %s 个", removed)
    except Exception:
        logger.exception("对话清理任务失败")
