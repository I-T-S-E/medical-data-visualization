"""对话会话与消息的持久化访问层。

设计要点：
- MySQL 为默认存储，表结构由 ``ensure_schema`` 幂等创建；
- 数据库不可用时自动退化为进程内存储，保证 WebSocket 服务仍可启动；
- 所有 SQL 使用参数化查询，不拼接外部输入；
- 会话默认保留 30 天，由 APScheduler 定时调用 ``cleanup_expired`` 清理。
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pymysql

from utils.db_config import get_db_config

logger = logging.getLogger("chat_repository")

DEFAULT_RETENTION_DAYS = 30

SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS chat_sessions (
  id VARCHAR(64) NOT NULL COMMENT '会话ID（客户端可复用）',
  client_id VARCHAR(64) DEFAULT NULL COMMENT '浏览器/设备标识',
  mode VARCHAR(20) NOT NULL DEFAULT 'general' COMMENT 'general / analyst',
  title VARCHAR(255) NOT NULL DEFAULT '新对话',
  context_json JSON NULL COMMENT '分析上下文（时间范围/疾病/性别）',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  expires_at DATETIME NOT NULL COMMENT '过期时间，默认创建后30天',
  PRIMARY KEY (id),
  KEY idx_chat_sessions_client (client_id, updated_at),
  KEY idx_chat_sessions_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='大模型对话会话';
"""

MESSAGES_DDL = """
CREATE TABLE IF NOT EXISTS chat_messages (
  seq BIGINT NOT NULL AUTO_INCREMENT,
  id VARCHAR(64) NOT NULL COMMENT '消息ID',
  session_id VARCHAR(64) NOT NULL,
  role VARCHAR(20) NOT NULL COMMENT 'user / assistant / system',
  content MEDIUMTEXT,
  status VARCHAR(20) NOT NULL DEFAULT 'done' COMMENT 'streaming/done/stopped/error',
  charts_json JSON NULL COMMENT 'ECharts 配置列表',
  tool_trace_json JSON NULL COMMENT '工具调用轨迹',
  usage_json JSON NULL COMMENT 'token 用量',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_chat_messages_seq (seq),
  KEY idx_chat_messages_session (session_id, seq),
  CONSTRAINT fk_chat_messages_session FOREIGN KEY (session_id)
    REFERENCES chat_sessions (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='大模型对话消息';
"""


def new_id(prefix: str = "") -> str:
    value = uuid.uuid4().hex
    return "{p}{v}".format(p=prefix, v=value) if prefix else value


def _json_load(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", errors="replace")
    try:
        return json.loads(value)
    except Exception:
        return default


def _json_dump(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _fmt(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    return str(value)


def _session_dto(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "sessionId": row.get("id"),
        "clientId": row.get("client_id"),
        "mode": row.get("mode") or "general",
        "title": row.get("title") or "新对话",
        "context": _json_load(row.get("context_json"), {}),
        "messageCount": int(row.get("message_count") or 0),
        "lastMessage": (row.get("last_message") or "")[:160],
        "createdAt": _fmt(row.get("created_at")),
        "updatedAt": _fmt(row.get("updated_at")),
        "expiresAt": _fmt(row.get("expires_at")),
    }


def _message_dto(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "messageId": row.get("id"),
        "sessionId": row.get("session_id"),
        "role": row.get("role"),
        "content": row.get("content") or "",
        "status": row.get("status") or "done",
        "charts": _json_load(row.get("charts_json"), []),
        "toolTrace": _json_load(row.get("tool_trace_json"), []),
        "usage": _json_load(row.get("usage_json"), {}),
        "createdAt": _fmt(row.get("created_at")),
        "updatedAt": _fmt(row.get("updated_at")),
    }


class MySQLChatRepository:
    """基于 MySQL 的会话仓储。每个方法短连接，适配 Socket.IO threading 模式。"""

    def __init__(self, retention_days: int = DEFAULT_RETENTION_DAYS):
        self.retention_days = retention_days
        self._schema_ready = False
        self._schema_lock = threading.Lock()

    @staticmethod
    def _connect():
        return pymysql.connect(
            **get_db_config(),
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
        )

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(SESSIONS_DDL)
                cur.execute(MESSAGES_DDL)
            finally:
                conn.close()
            self._schema_ready = True

    def healthcheck(self) -> bool:
        try:
            conn = self._connect()
            try:
                conn.cursor().execute("SELECT 1")
            finally:
                conn.close()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("对话仓储数据库不可用: %s", exc)
            return False

    def touch_session(
        self,
        session_id: str,
        client_id: Optional[str] = None,
        mode: str = "general",
        title: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.ensure_schema()
        now = datetime.now()
        expires_at = now + timedelta(days=self.retention_days)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM chat_sessions WHERE id=%s", (session_id,))
            existing = cur.fetchone()
            if existing:
                fields = ["updated_at=%s", "expires_at=%s"]
                params: List[Any] = [now, expires_at]
                if client_id:
                    fields.append("client_id=%s")
                    params.append(client_id)
                if mode:
                    fields.append("mode=%s")
                    params.append(mode)
                if title:
                    fields.append("title=%s")
                    params.append(title[:255])
                if context is not None:
                    fields.append("context_json=%s")
                    params.append(_json_dump(context))
                params.append(session_id)
                cur.execute(
                    "UPDATE chat_sessions SET {f} WHERE id=%s".format(f=", ".join(fields)),
                    tuple(params),
                )
            else:
                cur.execute(
                    "INSERT INTO chat_sessions "
                    "(id, client_id, mode, title, context_json, created_at, updated_at, expires_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        session_id,
                        client_id,
                        mode or "general",
                        (title or "新对话")[:255],
                        _json_dump(context or {}),
                        now,
                        now,
                        expires_at,
                    ),
                )
            cur.execute("SELECT * FROM chat_sessions WHERE id=%s", (session_id,))
            return _session_dto(cur.fetchone() or {})
        finally:
            conn.close()

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        self.ensure_schema()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM chat_sessions WHERE id=%s", (session_id,))
            row = cur.fetchone()
            return _session_dto(row) if row else None
        finally:
            conn.close()

    def list_sessions(
        self,
        client_id: Optional[str] = None,
        mode: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        self.ensure_schema()
        limit = max(1, min(int(limit or 50), 200))
        clauses = ["s.expires_at > NOW()"]
        params: List[Any] = []
        if client_id:
            clauses.append("s.client_id=%s")
            params.append(client_id)
        if mode:
            clauses.append("s.mode=%s")
            params.append(mode)
        params.append(limit)
        sql = (
            "SELECT s.*, "
            "(SELECT COUNT(*) FROM chat_messages m WHERE m.session_id=s.id) AS message_count, "
            "(SELECT LEFT(m.content, 160) FROM chat_messages m "
            " WHERE m.session_id=s.id AND m.role='user' "
            " ORDER BY m.seq DESC LIMIT 1) AS last_message "
            "FROM chat_sessions s WHERE {w} "
            "ORDER BY s.updated_at DESC LIMIT %s".format(w=" AND ".join(clauses))
        )
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(sql, tuple(params))
            return [_session_dto(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def update_session(
        self,
        session_id: str,
        title: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        self.ensure_schema()
        fields = ["updated_at=%s"]
        params: List[Any] = [datetime.now()]
        if title is not None:
            fields.append("title=%s")
            params.append(title[:255])
        if context is not None:
            fields.append("context_json=%s")
            params.append(_json_dump(context))
        params.append(session_id)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE chat_sessions SET {f} WHERE id=%s".format(f=", ".join(fields)),
                tuple(params),
            )
        finally:
            conn.close()
        return self.get_session(session_id)

    def delete_session(self, session_id: str) -> bool:
        self.ensure_schema()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("DELETE FROM chat_sessions WHERE id=%s", (session_id,))
            return cur.rowcount > 0
        finally:
            conn.close()

    def add_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        self.ensure_schema()
        message_id = message.get("messageId") or new_id("m_")
        now = datetime.now()
        created_at = message.get("createdAt") or now
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO chat_messages "
                "(id, session_id, role, content, status, charts_json, tool_trace_json, usage_json, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    message_id,
                    message["sessionId"],
                    message.get("role") or "user",
                    message.get("content") or "",
                    message.get("status") or "done",
                    _json_dump(message.get("charts") or []),
                    _json_dump(message.get("toolTrace") or []),
                    _json_dump(message.get("usage") or {}),
                    created_at,
                    now,
                ),
            )
        finally:
            conn.close()
        return self.get_message(message_id) or {}

    def update_message(self, message_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        self.ensure_schema()
        mapping = {
            "content": "content",
            "status": "status",
            "charts": "charts_json",
            "toolTrace": "tool_trace_json",
            "usage": "usage_json",
        }
        sets = ["updated_at=%s"]
        params: List[Any] = [datetime.now()]
        for key, column in mapping.items():
            if key in fields:
                sets.append("{c}=%s".format(c=column))
                value = fields[key]
                if key in ("charts", "toolTrace", "usage"):
                    value = _json_dump(value)
                params.append(value)
        params.append(message_id)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE chat_messages SET {s} WHERE id=%s".format(s=", ".join(sets)),
                tuple(params),
            )
        finally:
            conn.close()
        return self.get_message(message_id)

    def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        self.ensure_schema()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM chat_messages WHERE id=%s", (message_id,))
            row = cur.fetchone()
            return _message_dto(row) if row else None
        finally:
            conn.close()

    def list_messages(self, session_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        self.ensure_schema()
        limit = max(1, min(int(limit or 200), 500))
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM ("
                "  SELECT * FROM chat_messages WHERE session_id=%s ORDER BY seq DESC LIMIT %s"
                ") AS recent ORDER BY seq ASC",
                (session_id, limit),
            )
            return [_message_dto(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def cleanup_expired(self, retention_days: Optional[int] = None) -> int:
        """删除过期会话（消息由外键级联删除），返回删除会话数。"""
        self.ensure_schema()
        days = self.retention_days if retention_days is None else int(retention_days)
        cutoff = datetime.now() - timedelta(days=days)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("DELETE FROM chat_sessions WHERE expires_at < NOW() OR updated_at < %s", (cutoff,))
            return int(cur.rowcount or 0)
        finally:
            conn.close()


class MemoryChatRepository:
    """进程内降级实现，接口与 MySQLChatRepository 对齐。"""

    def __init__(self, retention_days: int = DEFAULT_RETENTION_DAYS):
        self.retention_days = retention_days
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._messages: Dict[str, List[Dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def ensure_schema(self) -> None:
        return None

    def healthcheck(self) -> bool:
        return True

    def _expired(self, session: Dict[str, Any]) -> bool:
        expires = session.get("expiresAt")
        if not expires:
            return False
        try:
            return datetime.strptime(expires, "%Y-%m-%dT%H:%M:%S") < datetime.now()
        except Exception:
            return False

    def touch_session(
        self,
        session_id: str,
        client_id: Optional[str] = None,
        mode: str = "general",
        title: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            now = datetime.now()
            session = self._sessions.get(session_id)
            if not session:
                session = {
                    "sessionId": session_id,
                    "clientId": client_id,
                    "mode": mode or "general",
                    "title": title or "新对话",
                    "context": context or {},
                    "createdAt": _fmt(now),
                    "updatedAt": _fmt(now),
                    "expiresAt": _fmt(now + timedelta(days=self.retention_days)),
                }
                self._sessions[session_id] = session
                self._messages.setdefault(session_id, [])
            else:
                if client_id:
                    session["clientId"] = client_id
                if mode:
                    session["mode"] = mode
                if title:
                    session["title"] = title[:255]
                if context is not None:
                    session["context"] = context
                session["updatedAt"] = _fmt(now)
                session["expiresAt"] = _fmt(now + timedelta(days=self.retention_days))
            return dict(session)

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            session = self._sessions.get(session_id)
            if not session or self._expired(session):
                return None
            return dict(session)

    def list_sessions(
        self,
        client_id: Optional[str] = None,
        mode: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            items = []
            for session in self._sessions.values():
                if self._expired(session):
                    continue
                if client_id and session.get("clientId") != client_id:
                    continue
                if mode and session.get("mode") != mode:
                    continue
                item = dict(session)
                messages = self._messages.get(session["sessionId"], [])
                item["messageCount"] = len(messages)
                user_messages = [m for m in messages if m.get("role") == "user"]
                item["lastMessage"] = (
                    (user_messages[-1].get("content") or "")[:160] if user_messages else ""
                )
                items.append(item)
        items.sort(key=lambda s: s.get("updatedAt") or "", reverse=True)
        return items[: max(1, min(int(limit or 50), 200))]

    def update_session(
        self,
        session_id: str,
        title: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                return None
            if title is not None:
                session["title"] = title[:255]
            if context is not None:
                session["context"] = context
            session["updatedAt"] = _fmt(datetime.now())
            return dict(session)

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            existed = self._sessions.pop(session_id, None) is not None
            self._messages.pop(session_id, None)
            return existed

    def add_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            now = datetime.now()
            item = {
                "messageId": message.get("messageId") or new_id("m_"),
                "sessionId": message["sessionId"],
                "role": message.get("role") or "user",
                "content": message.get("content") or "",
                "status": message.get("status") or "done",
                "charts": message.get("charts") or [],
                "toolTrace": message.get("toolTrace") or [],
                "usage": message.get("usage") or {},
                "createdAt": message.get("createdAt") or _fmt(now),
                "updatedAt": _fmt(now),
            }
            self._messages.setdefault(message["sessionId"], []).append(item)
            return dict(item)

    def update_message(self, message_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            for session_id, messages in self._messages.items():
                for item in messages:
                    if item["messageId"] == message_id:
                        for key in ("content", "status", "charts", "toolTrace", "usage"):
                            if key in fields:
                                item[key] = fields[key]
                        item["updatedAt"] = _fmt(datetime.now())
                        return dict(item)
        return None

    def get_message(self, message_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for messages in self._messages.values():
                for item in messages:
                    if item["messageId"] == message_id:
                        return dict(item)
        return None

    def list_messages(self, session_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            items = self._messages.get(session_id, [])
            return [dict(i) for i in items[-max(1, min(int(limit or 200), 500)):]]

    def cleanup_expired(self, retention_days: Optional[int] = None) -> int:
        with self._lock:
            expired = [sid for sid, s in self._sessions.items() if self._expired(s)]
            for sid in expired:
                self._sessions.pop(sid, None)
                self._messages.pop(sid, None)
            return len(expired)


def create_chat_repository(retention_days: int = DEFAULT_RETENTION_DAYS):
    """优先 MySQL；初始化失败时降级内存仓储。"""
    repo = MySQLChatRepository(retention_days=retention_days)
    try:
        repo.ensure_schema()
        if repo.healthcheck():
            logger.info("对话持久化使用 MySQL")
            return repo
    except Exception as exc:  # noqa: BLE001
        logger.warning("初始化 MySQL 对话仓储失败，降级为内存存储: %s", exc)
    logger.warning("对话持久化使用进程内存储（重启后丢失）")
    return MemoryChatRepository(retention_days=retention_days)
