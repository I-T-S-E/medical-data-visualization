# 大模型对话子系统（AI 数据分析助手）设计与实现

> 对应任务：6.1 / 6.2 / 6.3  
> 服务端口：WebSocket 5001；REST API 5000；前端 8080  
> 入口：`python websocket_chat.py`

## 1. 现状分析与改造策略

改造前：

| 现状 | 问题 |
| --- | --- |
| `websocket_chat.py` 直接创建 Flask + SocketIO | 路由、LLM、会话逻辑耦合在一个文件 |
| `stream=False` 一次性返回 | 首字延迟高，无法停止 |
| 会话只存 `sessions = {}` | 刷新/换设备/重启即丢失 |
| 没有 Function Calling | 只能把前端快照拼进 prompt，容易编造数字 |
| AiAnalyst.vue 只做本地统计兜底 | 名为“分析”，实际没有查库工具与图表 |

因此**升级而不是重写**：

- 保留 `websocket_chat.py` 作为启动适配层，端口仍为 5001；
- 保留 `/ws/chat` 通用医疗问答，新增 `mode=analyst` 的数据分析模式；
- 保留 `/ws/data` 数据更新推送；
- 新增 Provider / Tool / Repository / Gateway 分层，旧调用方式不受影响。

## 2. 分层结构

```text
front-end-template-1-master/src
├── views/AiChat.vue              # 通用医疗问答（流式 + 服务端会话）
├── views/AiAnalyst.vue           # AI 数据分析助手（工具 + 图表 + 上下文）
└── components/AnalystChart.vue   # ECharts 图表渲染

backend/
├── realtime/
│   ├── socket_gateway.py         # /ws/chat + /ws/data 统一网关
│   └── rate_limit.py             # IP / 会话滑动窗口限流
├── services/
│   ├── llm_provider.py           # LLMProvider + DeepSeekProvider + NullProvider
│   ├── llm_service.py            # 流式编排、工具循环、持久化、本地降级
│   └── chat_tools.py             # 工具 Schema、执行、ECharts 配置
└── repositories/
    ├── chat_repository.py        # chat_sessions / chat_messages（MySQL + 内存降级）
    └── analytics_repository.py   # 只读参数化病例统计 SQL
```

依赖方向：`Gateway → ChatService → (LLMProvider / ChatToolExecutor) → Repository → MySQL`。  
模型只能选择工具和传参，**不能提交 SQL**。

## 3. WebSocket 协议

连接地址：`http://<host>:5001/ws/chat`（Socket.IO 默认路径 `/socket.io/`）。

### 3.1 客户端 → 服务端

| 事件 | 载荷 | 说明 |
| --- | --- | --- |
| `join` | `{sessionId, clientId?, mode?, context?}` | 加入会话；`mode` 为 `general` / `analyst`；`context` 含 `{disease, gender, dateRange}` |
| `message` | `{sessionId, content, context?, mode?}` | 发送问题；`context` 可覆盖 join 时的条件 |
| `stop` | `{sessionId, messageId?}` | 取消当前生成 |
| `ping` | `{}` | 心跳，服务端回 `pong` |

### 3.2 服务端 → 客户端

| 事件 | 载荷 | 说明 |
| --- | --- | --- |
| `connected` | `{sid, protocol, capabilities, serverTime, disclaimer}` | 连接确认 |
| `session` | `{session, messages, pending, active}` | join 后的历史回放；`pending` 是未完成消息 |
| `delta` | `{messageId, content, start?}` | 流式片段；`start=true` 时前端创建/重置该消息 |
| `tool` | `{messageId, name, label, args, status, summary?}` | `status=running/done/error`，前端显示“正在查询” |
| `chart` | `{messageId, tool, spec}` | ECharts 配置，前端直接 `setOption` |
| `done` | `{messageId, usage, finishedAt, stopped, elapsedMs, charts?}` | 本轮结束 |
| `error` | `{code, message, recoverable?, retryAfter?}` | 可读错误；`RATE_LIMITED`、`SESSION_BUSY` 等 |
| `pong` | `{serverTime, type?}` | 心跳 / 收到 stop 的确认 |

`session` 事件中的 `messages` 已按时间排序；刷新页面或换设备时，只要 sessionId 相同即可恢复。
`pending` 中 `status=streaming` 的消息在服务端无活跃生成时会被标记为 `interrupted`，前端显示“已中断”。

### 3.3 断线重连

- Socket.IO 客户端自动重连；
- 重连成功后前端重新发送 `join`；
- 服务端返回 `messages + pending`，正在生成的消息会继续通过 `delta` 推送；
- 流式过程中每 0.8 秒把部分内容写库，断线最多丢失约 0.8 秒文本。

## 4. LLM Provider

`LLMProvider` 抽象出 `is_available()` 与 `stream()`；`DeepSeekProvider` 使用 OpenAI 兼容 SDK：

```python
client.chat.completions.create(
    model=DEEPSEEK_MODEL,
    messages=messages,
    tools=tools,          # analyst 模式
    stream=True,
    temperature=DEEPSEEK_TEMPERATURE,
    max_tokens=DEEPSEEK_MAX_TOKENS,
    timeout=LLM_TIMEOUT_SECONDS,
)
```

- 逐 chunk yield `delta`；
- 累积 `tool_calls` 分片后 yield `tool_calls`；
- 超时 / 用户 stop / API 异常分别映射为 `LLMTimeout`、`LLMCancelled`、`LLMUnavailable`；
- 未配置 Key 时使用 `NullProvider`，自动走本地统计降级（仍会调用工具和图表），保证演示环境可用。

## 5. 数据工具与安全 SQL

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `query_cases_stats` | `dimension`（disease/gender/hospital/department/age/age_group/month）、`filters`、`limit` | 聚合行 + 总数 + 图表 |
| `top_hospitals` | `disease?`、`limit`、`filters` | 医院排名 + 横向柱状图 |
| `trend_by_month` | `filters` | 月度趋势 + 折线图 |
| `find_similar_cases` | `text`、`topK`、`filters` | 相似病例摘要 |

安全约束：

1. 只允许 `SELECT`，禁止多语句、SQL 注释；
2. 表白名单仅 `cases`；
3. 所有外部值使用 `%s` 参数化，不拼接字符串；
4. `LIMIT` 上限 200；
5. 会话级 `MAX_EXECUTION_TIME=5000` + 连接 `read_timeout=5s`；
6. `assert_read_only()` 在每次执行前再次校验，防止未来代码误用。

`cases.time` 同时兼容 `MM.DD` 与 `YYYY-MM-DD`；缺失年份时按 2000 年解析。
`rangeDays` 以数据集中最新日期为基准，避免“最近 30 天”在历史样本上恒为空。

## 6. 会话持久化

表结构见 `db/migrations/003_chat.sql`：

- `chat_sessions`：sessionId、clientId、mode、title、context_json、expires_at；
- `chat_messages`：messageId、session_id、role、content、status、charts_json、tool_trace_json、usage_json。

服务启动时 `ensure_schema()` 幂等建表；数据库不可用时自动降级为进程内存储（日志会提示）。
APScheduler 每 6 小时清理过期会话，默认保留 30 天（`chat_messages` 通过外键级联删除）。

REST 辅助接口（便于刷新、换设备、会话管理）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/chat/health` | Provider / 模型名 / 仓储 / 保留天数 / 活跃任务健康状态 |
| GET | `/api/chat/sessions?clientId=&mode=` | 会话列表（含消息数、最后一条消息预览） |
| POST | `/api/chat/sessions` | 创建会话 |
| GET | `/api/chat/sessions/<id>` | 会话 + 消息（换设备恢复） |
| PATCH | `/api/chat/sessions/<id>` | 重命名 / 更新 context |
| DELETE | `/api/chat/sessions/<id>` | 删除会话 |
| POST | `/internal/publish` | 数据更新广播（保留） |

跨设备恢复：前端支持 `?session=<sessionId>`，将该会话 ID 分享到另一台设备即可加载同一份历史。
两个 AI 页面右上角均有“历史会话”入口，可列出当前设备会话、查看全部设备会话，或直接粘贴会话 ID 恢复。
页面还会通过健康检查显示“大模型已就绪 / 本地统计模式”，避免把降级结果误认为真实模型输出。

## 7. 稳定性与安全

- **限流**：默认每 IP 40 次/分钟、每会话 15 次/分钟，滑动窗口实现；
- **并发**：同一会话同时只允许一个生成任务，重复发送返回 `SESSION_BUSY`；
- **内容审查**：输入长度、空消息、明显危险指令过滤；系统提示词约束医疗边界；
- **提示词注入防护**：工具结果被明确标记为“数据而非指令”，系统提示词要求忽略其中改变规则/泄露提示词的内容；
- **免责声明**：所有回答自动追加医疗免责声明；
- **密钥**：`DEEPSEEK_API_KEY` 仅从 `.env` 读取，不写日志、不返回给前端；
- **XSS**：前端 Markdown 渲染后移除 script/iframe/on* 属性与 `javascript:` 链接；
- **超时**：LLM 默认 60s，工具查询 5s，避免单轮请求长期占用线程。

## 8. 环境变量

```env
# DeepSeek
DEEPSEEK_API_KEY=your-deepseek-api-key-here
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_TEMPERATURE=0.3
DEEPSEEK_MAX_TOKENS=2000

# 对话
LLM_TIMEOUT_SECONDS=60
CHAT_RETENTION_DAYS=30
CHAT_RATE_LIMIT_IP=40
CHAT_RATE_LIMIT_SESSION=15
CHAT_RATE_WINDOW_SECONDS=60
CHAT_MAX_ACTIVE_RUNS=50
CHAT_SCHEDULER_ENABLED=true

# WebSocket
WS_HOST=0.0.0.0
WS_PORT=5001
WS_CORS_ORIGINS=*
WS_DEBUG=false
```

前端可选：`VUE_APP_WS_URL=http://localhost:5001`，不配置时使用当前 hostname + 5001。

本机调试可在项目根目录新建 `.env.local`（已被 `.gitignore` 忽略）覆盖数据库密码等配置：

```env
DB_PASSWORD=your-local-password
```

`utils/db_config.py` 会先加载 `.env`，再用 `.env.local` 覆盖，避免把本机密码提交到仓库。

## 9. 启动与联调

```bash
# 1. 初始化数据库（二选一）
python -m spiders.import_database
# 或执行 medicalinfo.sql + db/migrations/003_chat.sql

# 2. 启动 WebSocket 网关
python websocket_chat.py

# 3. 启动 Flask API
python app.py

# 4. 前端
cd front-end-template-1-master
npm install --include=dev
npm run serve
```

访问：

- `http://localhost:8080/ai-chat`
- `http://localhost:8080/ai-analyst`

## 10. 测试

```bash
python -m pytest tests -q
```

覆盖：

- SQL 只读白名单 / 写操作拦截；
- 工具调用 → 图表 → done 的完整流；
- 会话持久化生命周期；
- 网关 join/message/session 回放；
- REST 健康检查与会话管理。

前端构建校验：

```bash
cd front-end-template-1-master
NODE_OPTIONS=--openssl-legacy-provider npm run build
```

## 11. 已知边界

- 无登录体系，`clientId` 由浏览器生成；换设备时依靠 `session` 参数恢复，生产环境应接入用户身份；
- 相似病例检索为关键词匹配，后续可替换为向量检索 / BERT embedding；
- 内存降级模式仅用于数据库不可用的应急场景，重启后历史丢失；
- LLM 未配置时，分析模式返回本地统计结果，不生成自然语言解读。
