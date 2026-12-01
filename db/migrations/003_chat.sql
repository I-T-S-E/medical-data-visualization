-- =====================================================================
-- 003_chat.sql
-- 任务(6)：大模型对话子系统的会话与消息持久化
-- 适用：MySQL 8.x，数据库 medicalinfo
-- 说明：服务启动时也会通过 backend.repositories.chat_repository.ensure_schema()
--       幂等建表；本脚本用于手动初始化 / 审计表结构。
-- =====================================================================

SET NAMES utf8mb4;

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
