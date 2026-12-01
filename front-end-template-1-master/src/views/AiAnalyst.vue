<template>
  <div class="ai-analyst">
    <!-- 顶部标题 -->
    <div class="aa-toolbar">
      <div class="aa-title">
        <span class="aa-title-bar"></span>
        <div>
          <h2>AI 数据分析助手</h2>
          <p>基于平台病例数据的工具查库分析，支持流式回答、图表与历史会话恢复</p>
        </div>
      </div>
      <div class="aa-actions">
        <span class="session-chip">会话 {{ shortSessionId }}</span>
        <span
          :class="[
            'llm-badge',
            llmAvailable === true ? 'ready' : llmAvailable === false ? 'local' : 'unknown',
          ]"
          :title="providerName || ''"
        >
          {{
            llmAvailable === true
              ? "大模型已就绪"
              : llmAvailable === false
              ? "本地统计模式"
              : "模型状态检测中"
          }}
        </span>
        <span :class="['conn-badge', connected ? 'online' : 'offline']">
          <i class="dot"></i>
          {{ connected ? "AI 服务已连接" : "AI 服务未连接" }}
        </span>
        <el-button size="mini" @click="historyVisible = true">历史会话</el-button>
        <el-button size="mini" @click="newSession">新对话</el-button>
        <el-button size="mini" @click="clearChat">清空</el-button>
      </div>
    </div>

    <div class="aa-layout">
      <!-- 对话区 -->
      <dv-border-box-10 class="chat-panel">
        <div class="chat-inner">
          <div class="context-bar">
            <span class="context-label">分析条件</span>
            <label class="context-item">
              疾病
              <select v-model="context.disease">
                <option value="">全部疾病</option>
                <option v-for="name in diseaseOptions" :key="name" :value="name">
                  {{ name }}
                </option>
              </select>
            </label>
            <label class="context-item">
              性别
              <select v-model="context.gender">
                <option value="">全部</option>
                <option value="男">男</option>
                <option value="女">女</option>
              </select>
            </label>
            <label class="context-item">
              时间范围
              <select v-model="context.range">
                <option value="all">全部时间</option>
                <option value="recent7">最近 7 天</option>
                <option value="recent30">最近 30 天</option>
                <option value="recent90">最近 90 天</option>
              </select>
            </label>
            <span class="context-hint">条件随问题发送，助手会调用只读数据工具</span>
          </div>

          <div ref="messageList" class="message-list">
            <div v-if="!messages.length && !loading" class="welcome">
              <div class="welcome-icon">AI</div>
              <h3>您好，我是 AI 数据分析助手</h3>
              <p>
                我可以调用平台数据工具，回答疾病分布、医院排名、年龄性别特征、月度趋势与相似病例等问题。
                当前平台共有 {{ formatNumber(totalCases) }} 条病例数据。
              </p>
              <p v-if="llmAvailable === false" class="local-hint">
                当前未配置可用的大模型 API Key，将使用平台本地统计降级；配置后重启 WebSocket 服务即可获得自然语言解读。
              </p>
              <div class="prompt-grid">
                <div
                  v-for="(prompt, index) in quickPrompts"
                  :key="index"
                  class="prompt-card"
                  @click="ask(prompt)"
                >
                  <span class="prompt-title">{{ prompt.title }}</span>
                  <span class="prompt-desc">{{ prompt.desc }}</span>
                </div>
              </div>
            </div>

            <div
              v-for="message in messages"
              :key="message.id"
              :class="['message-row', message.role]"
            >
              <div class="avatar">{{ message.role === 'assistant' ? 'AI' : '我' }}</div>
              <div class="message-body">
                <div class="message-meta">
                  {{ message.role === 'assistant' ? 'AI 数据分析助手' : '您' }}
                  <span>{{ message.time }}</span>
                  <span v-if="message.status === 'streaming' && isActiveMessage(message)" class="live-tag">
                    生成中
                  </span>
                  <span v-else-if="message.status === 'interrupted'" class="interrupt-tag">已中断</span>
                </div>

                <div v-if="message.tools && message.tools.length" class="tool-strip">
                  <span
                    v-for="(tool, index) in message.tools"
                    :key="index"
                    :class="['tool-chip', tool.status]"
                    :title="tool.summary || ''"
                  >
                    <i class="tool-dot"></i>
                    {{ tool.status === "running" ? "正在查询：" : "" }}{{ tool.label || tool.name }}
                  </span>
                </div>

                <div v-if="message.charts && message.charts.length" class="chart-list">
                  <analyst-chart
                    v-for="(chart, index) in message.charts"
                    :key="chart.id || index"
                    :spec="chart.spec"
                  />
                </div>

                <div
                  v-if="message.content || message.status === 'streaming'"
                  class="message-content"
                  v-html="formatMessage(message.content)"
                ></div>

                <div v-if="message.status === 'error'" class="error-note">
                  本次生成出现异常，已保留可用的部分结果，可重试或缩小筛选范围。
                </div>

                <div v-if="message.usage && message.usage.totalTokens" class="usage-note">
                  tokens {{ message.usage.totalTokens }}{{ message.usage.estimated ? "（估算）" : "" }}
                </div>
              </div>
            </div>

            <div v-if="loading && !hasStreamingMessage" class="message-row assistant">
              <div class="avatar">AI</div>
              <div class="message-body">
                <div class="message-meta">AI 数据分析助手<span>正在分析…</span></div>
                <div class="typing"><i></i><i></i><i></i></div>
              </div>
            </div>
          </div>

          <div class="composer">
            <textarea
              ref="input"
              v-model="input"
              rows="2"
              placeholder="例如：最近一个月高血压患者年龄分布 / 哪些医院肺炎病例最多？"
              @keydown.enter.exact.prevent="send"
            ></textarea>
            <div class="composer-actions">
              <span class="composer-tip">Enter 发送 · Shift + Enter 换行</span>
              <div class="composer-buttons">
                <el-button
                  v-if="loading"
                  size="mini"
                  type="danger"
                  plain
                  :disabled="stopping"
                  @click="stopGeneration"
                >
                  {{ stopping ? "正在停止…" : "停止生成" }}
                </el-button>
                <el-button
                  size="mini"
                  type="primary"
                  :loading="loading && !stopping"
                  :disabled="!input.trim() || loading"
                  @click="send"
                >
                  发送
                </el-button>
              </div>
            </div>
          </div>
        </div>
      </dv-border-box-10>

      <!-- 数据速览 -->
      <div class="side-column">
        <dv-border-box-12 class="side-panel snapshot-panel">
          <div class="side-inner">
            <div class="side-head">
              <span class="side-title">当前数据速览</span>
              <span class="side-tip">{{ snapshot.freshness.human || "同步中" }}</span>
            </div>
            <div class="snapshot-kpis">
              <div class="snapshot-kpi">
                <div class="kpi-label">病例总量</div>
                <div class="kpi-value">{{ formatNumber(totalCases) }}</div>
              </div>
              <div class="snapshot-kpi">
                <div class="kpi-label">今日新增</div>
                <div class="kpi-value">{{ formatNumber(snapshot.summary.todayNew || 0) }}</div>
              </div>
              <div class="snapshot-kpi">
                <div class="kpi-label">疾病种类</div>
                <div class="kpi-value">{{ snapshot.summary.diseaseKinds || 0 }}</div>
              </div>
              <div class="snapshot-kpi">
                <div class="kpi-label">医院数量</div>
                <div class="kpi-value">{{ snapshot.summary.hospitalKinds || 0 }}</div>
              </div>
            </div>

            <div class="side-block">
              <div class="side-block-title">疾病分布 Top 5</div>
              <div v-for="item in topDiseases" :key="item.name" class="bar-item">
                <div class="bar-top">
                  <span>{{ item.name }}</span>
                  <span>{{ item.value }}</span>
                </div>
                <div class="bar-track">
                  <div class="bar-fill" :style="{ width: item.percent + '%' }"></div>
                </div>
              </div>
            </div>

            <div class="side-block">
              <div class="side-block-title">医院病例数 Top 5</div>
              <div
                v-for="(item, index) in topHospitals"
                :key="item.name"
                class="rank-item"
              >
                <span :class="['rank-index', index < 3 ? 'hot' : '']">{{ index + 1 }}</span>
                <span class="rank-name">{{ item.name }}</span>
                <span class="rank-value">{{ item.value }}</span>
              </div>
              <div v-if="!topHospitals.length" class="side-empty">暂无医院数据</div>
            </div>

            <div class="side-block sync-info">
              <div class="side-block-title">最近同步</div>
              <div class="sync-line">
                <span>批次</span>
                <span>#{{ snapshot.freshness.batchId || "-" }}</span>
              </div>
              <div class="sync-line">
                <span>时间</span>
                <span>{{ snapshot.freshness.lastSyncAt || "-" }}</span>
              </div>
              <div class="sync-line">
                <span>结果</span>
                <span>{{ snapshot.freshness.statusLabel || "-" }}</span>
              </div>
            </div>
          </div>
        </dv-border-box-12>

        <div class="disclaimer">
          <strong>医疗免责声明：</strong>分析结果由大模型基于平台脱敏病例数据生成，仅供科研与健康管理参考，不构成诊断或处方建议；如有不适请及时就医。
        </div>
      </div>
    </div>

    <session-history
      :visible="historyVisible"
      mode="analyst"
      :client-id="clientId"
      :current-session-id="sessionId"
      :api-base="wsBaseUrl()"
      @select="restoreSession"
      @deleted="handleSessionDeleted"
      @close="historyVisible = false"
    />
  </div>
</template>

<script>
import io from "socket.io-client";
import { marked } from "marked";
import AnalystChart from "@/components/AnalystChart.vue";
import SessionHistory from "@/components/SessionHistory.vue";
import { fetchMonitorOverview } from "@/api/monitor";

const SESSION_KEY = "ai_analyst_session_v2";
const CLIENT_KEY = "ai_analyst_client_id";
const RANGE_LABELS = {
  all: "全部时间",
  recent7: "最近 7 天",
  recent30: "最近 30 天",
  recent90: "最近 90 天",
};

function randomId(prefix) {
  return (
    prefix +
    Date.now().toString(36) +
    Math.random().toString(36).slice(2, 10)
  );
}

export default {
  name: "AiAnalyst",
  components: { AnalystChart, SessionHistory },
  data() {
    return {
      messages: [],
      input: "",
      loading: false,
      stopping: false,
      connected: false,
      socket: null,
      sessionId: "",
      clientId: "",
      currentAssistantId: null,
      historyVisible: false,
      llmAvailable: null,
      providerName: "",
      context: {
        disease: "",
        gender: "",
        range: "all",
      },
      snapshot: {
        summary: {},
        freshness: {},
        distributions: { disease: [], gender: [], age: [], hospital: [] },
      },
      pollTimer: null,
      healthTimer: null,
      quickPrompts: [
        {
          title: "疾病分布",
          desc: "当前哪些疾病最多？",
          question: "当前平台病例中哪些疾病最多？请列出前 5 名并分析占比。",
        },
        {
          title: "医院排名",
          desc: "哪些医院病例最多？",
          question: "按病例数统计，当前数据中病例最多的医院有哪些？请给出前 5 名。",
        },
        {
          title: "年龄特征",
          desc: "最近一个月年龄分布",
          question: "最近一个月高血压患者的年龄分布如何？请按年龄段统计。",
        },
        {
          title: "月度趋势",
          desc: "病例随月份如何变化？",
          question: "请分析平台病例的月度趋势，并说明数据覆盖的时间范围。",
        },
      ],
    };
  },
  computed: {
    totalCases() {
      return this.snapshot.summary.totalCases || 0;
    },
    diseaseOptions() {
      return (this.snapshot.distributions.disease || []).map((item) => item.name);
    },
    topDiseases() {
      const list = this.snapshot.distributions.disease || [];
      const max = list.length ? list[0].value : 1;
      return list.slice(0, 5).map((item) => ({
        name: item.name,
        value: item.value,
        percent: Math.round((item.value / Math.max(max, 1)) * 100),
      }));
    },
    topHospitals() {
      return (this.snapshot.distributions.hospital || []).slice(0, 5);
    },
    shortSessionId() {
      return this.sessionId ? this.sessionId.slice(-8) : "-";
    },
    hasStreamingMessage() {
      return this.messages.some(
        (m) => m.role === "assistant" && m.status === "streaming"
      );
    },
    contextText() {
      return [
        "疾病=" + (this.context.disease || "全部"),
        "性别=" + (this.context.gender || "全部"),
        "时间=" + (RANGE_LABELS[this.context.range] || "全部时间"),
      ].join("；");
    },
  },
  async mounted() {
    this.clientId = this.ensureClientId();
    this.sessionId = this.ensureSessionId();
    await this.loadSnapshot();
    this.checkHealth();
    this.connectSocket();
    this.pollTimer = setInterval(this.loadSnapshot, 30000);
    this.healthTimer = setInterval(this.checkHealth, 60000);
  },
  beforeDestroy() {
    if (this.pollTimer) clearInterval(this.pollTimer);
    if (this.healthTimer) clearInterval(this.healthTimer);
    if (this.socket) {
      this.socket.disconnect();
      this.socket = null;
    }
  },
  methods: {
    ensureClientId() {
      let id = "";
      try {
        id = localStorage.getItem(CLIENT_KEY) || "";
      } catch (e) {
        id = "";
      }
      if (!id) {
        id = randomId("c_");
        try {
          localStorage.setItem(CLIENT_KEY, id);
        } catch (e) {
          // ignore
        }
      }
      return id;
    },
    ensureSessionId() {
      let id = "";
      try {
        const params = new URLSearchParams(window.location.search);
        id = params.get("session") || localStorage.getItem(SESSION_KEY) || "";
      } catch (e) {
        id = "";
      }
      if (!id) id = randomId("s_");
      try {
        localStorage.setItem(SESSION_KEY, id);
      } catch (e) {
        // ignore
      }
      return id;
    },
    formatNumber(value) {
      return Number(value || 0).toLocaleString("zh-CN");
    },
    async loadSnapshot() {
      try {
        const res = await fetchMonitorOverview();
        if (res.code === 200 && res.data) this.snapshot = res.data;
      } catch (err) {
        // 概览失败不影响对话
      }
    },
    wsBaseUrl() {
      if (process.env.VUE_APP_WS_URL) return process.env.VUE_APP_WS_URL;
      return "http://" + window.location.hostname + ":5001";
    },
    async checkHealth() {
      try {
        const res = await fetch(this.wsBaseUrl() + "/api/chat/health");
        const body = await res.json();
        if (body.code === 200 && body.data) {
          this.llmAvailable = !!body.data.llmAvailable;
          this.providerName = body.data.model || body.data.provider || "";
        }
      } catch (e) {
        this.llmAvailable = null;
      }
    },
    syncUrlSession(sessionId) {
      try {
        const url = new URL(window.location.href);
        url.searchParams.set("session", sessionId);
        window.history.replaceState({}, "", url.toString());
      } catch (e) {
        // ignore
      }
    },
    connectSocket() {
      try {
        this.socket = io(this.wsBaseUrl() + "/ws/chat", {
          path: "/socket.io/",
          transports: ["websocket", "polling"],
          reconnection: true,
          reconnectionDelay: 1500,
          reconnectionAttempts: Infinity,
        });
        this.socket.on("connect", () => {
          this.connected = true;
          this.sendJoin();
        });
        this.socket.on("disconnect", () => {
          this.connected = false;
        });
        this.socket.on("connect_error", () => {
          this.connected = false;
        });
        this.socket.on("connected", () => {
          this.connected = true;
        });
        this.socket.on("session", this.handleSession);
        this.socket.on("delta", this.handleDelta);
        this.socket.on("tool", this.handleTool);
        this.socket.on("chart", this.handleChart);
        this.socket.on("done", this.handleDone);
        this.socket.on("error", this.handleError);
        this.socket.on("pong", this.handlePong);
      } catch (err) {
        this.connected = false;
      }
    },
    sendJoin() {
      if (!this.socket || !this.socket.connected) return;
      this.socket.emit("join", {
        sessionId: this.sessionId,
        clientId: this.clientId,
        mode: "analyst",
        context: this.normalizedContext(),
      });
    },
    normalizedContext() {
      return {
        disease: this.context.disease,
        gender: this.context.gender,
        dateRange: this.context.range,
      };
    },
    mapServerMessage(message) {
      return {
        id: message.messageId,
        role: message.role,
        content: message.content || "",
        time: this.formatTime(message.createdAt),
        status: message.status || "done",
        charts: message.charts || [],
        tools: this.mapToolTrace(message.toolTrace || []),
        usage: message.usage || {},
      };
    },
    mapToolTrace(trace) {
      return trace.map((item) => ({
        name: item.name,
        label: item.label || item.name,
        args: item.args || {},
        status: item.ok === false ? "error" : "done",
        summary: item.summary || item.error || "",
      }));
    },
    handleSession(data) {
      if (!data || !data.session) return;
      if (data.session.sessionId !== this.sessionId) return;
      this.sessionId = data.session.sessionId;
      try {
        localStorage.setItem(SESSION_KEY, this.sessionId);
      } catch (e) {
        // ignore
      }
      this.syncUrlSession(this.sessionId);
      this.messages = (data.messages || []).map(this.mapServerMessage);
      this.currentAssistantId = null;
      if (data.active && data.pending && data.pending.length) {
        const pending = data.pending[data.pending.length - 1];
        this.currentAssistantId = pending.messageId;
        this.loading = true;
      } else {
        this.loading = false;
      }
      this.$nextTick(this.scrollToBottom);
    },
    ensureAssistantMessage(messageId, createOptions) {
      let message = this.messages.find((m) => m.id === messageId);
      if (message) return message;
      message = {
        id: messageId || randomId("m_"),
        role: "assistant",
        content: "",
        time: this.formatTime(new Date().toISOString()),
        status: "streaming",
        charts: [],
        tools: [],
        usage: {},
        ...(createOptions || {}),
      };
      this.messages.push(message);
      return message;
    },
    handleDelta(data) {
      if (!data) return;
      if (data.sessionId && data.sessionId !== this.sessionId) return;
      if (data.start) {
        const existing = this.messages.find((m) => m.id === data.messageId);
        if (existing) {
          existing.content = "";
          existing.status = "streaming";
        } else {
          this.ensureAssistantMessage(data.messageId, { status: "streaming" });
        }
        this.currentAssistantId = data.messageId;
        this.loading = true;
      } else if (data.content) {
        const message = this.ensureAssistantMessage(data.messageId, {
          status: "streaming",
        });
        message.content = (message.content || "") + data.content;
        message.status = "streaming";
        this.currentAssistantId = data.messageId;
        this.loading = true;
      }
      this.$nextTick(this.scrollToBottom);
    },
    handleTool(data) {
      if (!data) return;
      if (data.sessionId && data.sessionId !== this.sessionId) return;
      const message = this.ensureAssistantMessage(data.messageId);
      if (!message.tools) message.tools = [];
      const label = data.label || data.name;
      const existing = message.tools.find(
        (t) => t.name === data.name && t.status === "running"
      );
      if (data.status === "running") {
        message.tools.push({
          name: data.name,
          label,
          args: data.args || {},
          status: "running",
          summary: "",
        });
      } else if (existing) {
        existing.status = data.status;
        existing.summary = data.summary || data.error || "";
      } else {
        message.tools.push({
          name: data.name,
          label,
          args: data.args || {},
          status: data.status,
          summary: data.summary || data.error || "",
        });
      }
      this.$nextTick(this.scrollToBottom);
    },
    handleChart(data) {
      if (!data || !data.spec) return;
      if (data.sessionId && data.sessionId !== this.sessionId) return;
      const message = this.ensureAssistantMessage(data.messageId);
      if (!message.charts) message.charts = [];
      const exists = message.charts.some(
        (chart) => JSON.stringify(chart.spec) === JSON.stringify(data.spec)
      );
      if (!exists) {
        message.charts.push({
          id: randomId("chart_"),
          tool: data.tool,
          spec: data.spec,
        });
      }
      this.$nextTick(this.scrollToBottom);
    },
    handleDone(data) {
      if (!data) return;
      if (data.sessionId && data.sessionId !== this.sessionId) return;
      const message = this.messages.find((m) => m.id === data.messageId);
      if (message) {
        message.status = data.stopped ? "stopped" : "done";
        message.usage = data.usage || {};
        if (data.charts && data.charts.length && !message.charts.length) {
          message.charts = data.charts;
        }
      }
      this.loading = false;
      this.stopping = false;
      this.currentAssistantId = null;
      if (data.degraded) {
        this.$message.warning("大模型暂不可用，已返回本地统计降级结果");
      }
      this.$nextTick(this.scrollToBottom);
    },
    handleError(data) {
      if (!data) return;
      if (data.sessionId && data.sessionId !== this.sessionId) return;
      const fatal = [
        "RATE_LIMITED",
        "SESSION_BUSY",
        "SERVER_BUSY",
        "INVALID_INPUT",
        "CHAT_FAILED",
        "JOIN_FAILED",
        "NOT_GENERATING",
      ].includes(data.code);
      this.$message({
        type: fatal ? "warning" : "error",
        message: data.message || "分析服务异常",
        duration: 5000,
      });
      if (fatal) {
        this.loading = false;
        this.stopping = false;
      }
    },
    handlePong(data) {
      if (data && data.type === "stopping") {
        // 等待服务端发送 done
      }
    },
    ask(prompt) {
      this.input = prompt.question;
      this.$nextTick(() => this.send());
    },
    send() {
      const text = this.input.trim();
      if (!text || this.loading) return;
      if (!this.connected || !this.socket) {
        this.messages.push({
          id: randomId("m_"),
          role: "user",
          content: text,
          time: this.currentTime(),
          status: "done",
          charts: [],
          tools: [],
        });
        this.messages.push({
          id: randomId("m_"),
          role: "assistant",
          content: this.buildLocalAnswer(text),
          time: this.currentTime(),
          status: "done",
          charts: [],
          tools: [],
        });
        this.input = "";
        this.$nextTick(this.scrollToBottom);
        return;
      }
      this.messages.push({
        id: randomId("m_"),
        role: "user",
        content: text,
        time: this.currentTime(),
        status: "done",
        charts: [],
        tools: [],
      });
      this.input = "";
      this.loading = true;
      this.stopping = false;
      this.currentAssistantId = null;
      this.socket.emit("message", {
        sessionId: this.sessionId,
        content: text,
        mode: "analyst",
        context: this.normalizedContext(),
        clientId: this.clientId,
      });
      this.$nextTick(this.scrollToBottom);
    },
    stopGeneration() {
      if (!this.socket || !this.connected) return;
      this.stopping = true;
      this.socket.emit("stop", {
        sessionId: this.sessionId,
        messageId: this.currentAssistantId,
      });
    },
    newSession() {
      if (this.loading && this.socket && this.connected) {
        this.socket.emit("stop", { sessionId: this.sessionId });
      }
      this.sessionId = randomId("s_");
      try {
        localStorage.setItem(SESSION_KEY, this.sessionId);
      } catch (e) {
        // ignore
      }
      this.syncUrlSession(this.sessionId);
      this.messages = [];
      this.loading = false;
      this.stopping = false;
      this.currentAssistantId = null;
      this.sendJoin();
    },
    restoreSession(sessionId) {
      if (!sessionId || sessionId === this.sessionId) return;
      if (this.loading && this.socket && this.connected) {
        this.socket.emit("stop", { sessionId: this.sessionId });
      }
      this.sessionId = sessionId;
      try {
        localStorage.setItem(SESSION_KEY, sessionId);
      } catch (e) {
        // ignore
      }
      this.syncUrlSession(sessionId);
      this.messages = [];
      this.loading = false;
      this.stopping = false;
      this.currentAssistantId = null;
      this.sendJoin();
      this.$message.success("正在恢复会话 " + sessionId.slice(-8));
    },
    handleSessionDeleted(sessionId) {
      if (sessionId === this.sessionId) {
        this.newSession();
      }
    },
    clearChat() {
      this.$confirm("确认清空当前会话？服务端历史记录也会删除。", "清空会话", {
        confirmButtonText: "清空",
        cancelButtonText: "取消",
        type: "warning",
      })
        .then(async () => {
          try {
            await fetch(
              this.wsBaseUrl() + "/api/chat/sessions/" + this.sessionId,
              { method: "DELETE" }
            );
          } catch (e) {
            // ignore
          }
          this.newSession();
        })
        .catch(() => {});
    },
    isActiveMessage(message) {
      return message.id === this.currentAssistantId;
    },
    buildLocalAnswer(question) {
      const q = String(question || "");
      const total = this.totalCases || 1;
      const lines = ["### 本地数据速览", "", "> AI 服务未连接，以下为平台本地实时统计结果。", ""];
      if (/医院/.test(q)) {
        lines.push("#### 医院病例数 Top5", "");
        this.topHospitals.forEach((item, index) => {
          lines.push(`${index + 1}. ${item.name}：${item.value} 例`);
        });
      } else if (/年龄/.test(q)) {
        lines.push("#### 年龄分布", "");
        (this.snapshot.distributions.age || []).forEach((item) => {
          lines.push(
            `- ${item.name}：${item.value} 例（${((item.value / total) * 100).toFixed(1)}%）`
          );
        });
      } else if (/性别/.test(q)) {
        lines.push("#### 性别构成", "");
        (this.snapshot.distributions.gender || []).forEach((item) => {
          lines.push(
            `- ${item.name}：${item.value} 例（${((item.value / total) * 100).toFixed(1)}%）`
          );
        });
      } else if (/趋势|月份|月度|时间/.test(q)) {
        lines.push("#### 月度病例趋势", "");
        (this.snapshot.distributions.month || []).forEach((item) => {
          lines.push(`- ${item.name}：${item.value} 例`);
        });
      } else {
        lines.push("#### 疾病分布 Top5", "");
        this.topDiseases.forEach((item, index) => {
          lines.push(
            `${index + 1}. ${item.name}：${item.value} 例（${((item.value / total) * 100).toFixed(1)}%）`
          );
        });
      }
      lines.push("");
      lines.push("> 医疗免责声明：以上为平台本地统计，仅供参考，不替代医生诊断。");
      return lines.join("\n");
    },
    formatMessage(content) {
      try {
        marked.setOptions({ breaks: true, gfm: true, headerIds: false, mangle: false });
        const html = marked.parse(content || "");
        return this.sanitizeHtml(html);
      } catch (err) {
        return String(content || "").replace(/\n/g, "<br>");
      }
    },
    sanitizeHtml(html) {
      const div = document.createElement("div");
      div.innerHTML = html;
      div
        .querySelectorAll("script,iframe,object,embed,style,link,meta,form")
        .forEach((node) => node.remove());
      div.querySelectorAll("*").forEach((node) => {
        Array.from(node.attributes || []).forEach((attr) => {
          const name = attr.name.toLowerCase();
          const value = String(attr.value || "");
          if (
            name.startsWith("on") ||
            (["href", "src", "xlink:href"].includes(name) &&
              /^\s*javascript:/i.test(value))
          ) {
            node.removeAttribute(attr.name);
          }
        });
      });
      return div.innerHTML;
    },
    formatTime(value) {
      if (!value) return this.currentTime();
      const date = new Date(value);
      if (isNaN(date.getTime())) return String(value).slice(11, 16);
      return (
        date.getHours().toString().padStart(2, "0") +
        ":" +
        date.getMinutes().toString().padStart(2, "0")
      );
    },
    currentTime() {
      const now = new Date();
      return (
        now.getHours().toString().padStart(2, "0") +
        ":" +
        now.getMinutes().toString().padStart(2, "0")
      );
    },
    scrollToBottom() {
      const container = this.$refs.messageList;
      if (!container) return;
      const nearBottom =
        container.scrollHeight - container.scrollTop - container.clientHeight < 160;
      if (nearBottom || this.loading) {
        container.scrollTop = container.scrollHeight;
      }
    },
  },
};
</script>

<style lang="less" scoped>
.ai-analyst {
  color: #cfe4ff;
  padding: 2px 6px 16px;
}

.aa-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
  .aa-title {
    display: flex;
    align-items: center;
    .aa-title-bar {
      width: 4px;
      height: 38px;
      border-radius: 4px;
      margin-right: 12px;
      background: linear-gradient(180deg, #9b8cff, #4fa3ff);
      box-shadow: 0 0 12px rgba(155, 140, 255, 0.5);
    }
    h2 {
      font-size: 20px;
      color: #eaf4ff;
      letter-spacing: 1px;
    }
    p {
      margin-top: 4px;
      font-size: 12px;
      color: #7fa8d4;
    }
  }
  .aa-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: 10px;
  }
}

.session-chip {
  font-size: 11px;
  color: #6f90b5;
  padding: 4px 10px;
  border-radius: 12px;
  background: rgba(20, 46, 80, 0.45);
}

.conn-badge {
  display: inline-flex;
  align-items: center;
  font-size: 12px;
  padding: 5px 12px;
  border-radius: 14px;
  border: 1px solid rgba(79, 163, 255, 0.35);
  color: #8fb6dd;
  background: rgba(20, 46, 80, 0.55);
  .dot {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    margin-right: 6px;
    background: #6b7f98;
  }
  &.online {
    color: #37e2c4;
    border-color: rgba(55, 226, 196, 0.4);
    .dot {
      background: #37e2c4;
      box-shadow: 0 0 8px #37e2c4;
    }
  }
}

.llm-badge {
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  padding: 4px 10px;
  border-radius: 12px;
  border: 1px solid rgba(79, 163, 255, 0.25);
  color: #8fb6dd;
  background: rgba(20, 46, 80, 0.4);
  &.ready {
    color: #37e2c4;
    border-color: rgba(55, 226, 196, 0.35);
  }
  &.local {
    color: #f7b84b;
    border-color: rgba(247, 184, 75, 0.35);
  }
}

.local-hint {
  color: #f7b84b !important;
  background: rgba(247, 184, 75, 0.08);
  border: 1px dashed rgba(247, 184, 75, 0.3);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 11px !important;
}

.aa-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 12px;
  align-items: stretch;
}

.chat-panel {
  height: calc(100vh - 170px);
  min-height: 620px;
  .chat-inner {
    height: 100%;
    padding: 14px 18px;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
  }
}

.context-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px dashed rgba(79, 163, 255, 0.18);
  font-size: 12px;
  .context-label {
    color: #8fb6dd;
  }
  .context-item {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: #7fa8d4;
    select {
      background: rgba(10, 32, 62, 0.9);
      color: #cfe4ff;
      border: 1px solid rgba(79, 163, 255, 0.35);
      border-radius: 6px;
      padding: 4px 8px;
      font-size: 12px;
      outline: none;
      option {
        background: #0a2040;
      }
    }
  }
  .context-hint {
    margin-left: auto;
    color: #5f7f9f;
    font-size: 11px;
  }
}

.message-list {
  flex: 1;
  overflow-y: auto;
  padding: 14px 4px 8px;
  &::-webkit-scrollbar {
    width: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: rgba(79, 163, 255, 0.35);
    border-radius: 3px;
  }
}

.welcome {
  max-width: 680px;
  margin: 24px auto 0;
  text-align: center;
  .welcome-icon {
    width: 54px;
    height: 54px;
    margin: 0 auto 12px;
    border-radius: 50%;
    line-height: 54px;
    font-weight: 700;
    color: #071a33;
    background: linear-gradient(135deg, #9b8cff, #4fd1ff);
    box-shadow: 0 0 20px rgba(79, 209, 255, 0.35);
  }
  h3 {
    font-size: 18px;
    color: #e3f1ff;
  }
  p {
    margin: 8px 0 18px;
    font-size: 12px;
    color: #7fa8d4;
    line-height: 1.7;
  }
}

.prompt-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
}
.prompt-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  border-radius: 8px;
  border: 1px solid rgba(79, 163, 255, 0.25);
  background: rgba(12, 34, 64, 0.6);
  cursor: pointer;
  transition: all 0.2s;
  text-align: left;
  &:hover {
    border-color: rgba(79, 209, 255, 0.6);
    background: rgba(20, 48, 86, 0.7);
    transform: translateY(-2px);
  }
  .prompt-title {
    color: #4fd1ff;
    font-size: 13px;
  }
  .prompt-desc {
    color: #7fa8d4;
    font-size: 11px;
  }
}

.message-row {
  display: flex;
  gap: 10px;
  margin-bottom: 18px;
  .avatar {
    flex: 0 0 34px;
    height: 34px;
    border-radius: 50%;
    text-align: center;
    line-height: 34px;
    font-size: 12px;
    font-weight: 600;
  }
  .message-body {
    max-width: 82%;
    min-width: 0;
    flex: 1;
  }
  .message-meta {
    font-size: 11px;
    color: #7fa8d4;
    margin-bottom: 5px;
    span {
      margin-left: 8px;
      color: #5f7f9f;
    }
    .live-tag {
      color: #37e2c4;
    }
    .interrupt-tag {
      color: #f7b84b;
    }
  }
  .message-content {
    padding: 10px 14px;
    border-radius: 8px;
    font-size: 13px;
    line-height: 1.8;
    color: #d7e9ff;
    word-break: break-word;
  }
  &.user {
    flex-direction: row-reverse;
    .avatar {
      background: linear-gradient(135deg, #1f66c9, #4fa3ff);
      color: #fff;
    }
    .message-body {
      text-align: right;
    }
    .message-content {
      text-align: left;
      background: rgba(31, 102, 201, 0.28);
      border: 1px solid rgba(79, 163, 255, 0.28);
    }
  }
  &.assistant {
    .avatar {
      background: linear-gradient(135deg, #9b8cff, #4fd1ff);
      color: #071a33;
    }
    .message-content {
      background: rgba(12, 34, 64, 0.75);
      border: 1px solid rgba(79, 163, 255, 0.18);
    }
  }
}

.tool-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
.tool-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  padding: 3px 9px;
  border-radius: 12px;
  color: #9fc0e0;
  background: rgba(79, 163, 255, 0.08);
  border: 1px solid rgba(79, 163, 255, 0.2);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  .tool-dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: #4fd1ff;
  }
  &.running {
    color: #f7b84b;
    border-color: rgba(247, 184, 75, 0.35);
    .tool-dot {
      background: #f7b84b;
      animation: pulse 1s infinite ease-in-out;
    }
  }
  &.error {
    color: #ff8f8f;
    border-color: rgba(255, 122, 122, 0.35);
    .tool-dot {
      background: #ff7a7a;
    }
  }
}
@keyframes pulse {
  0%,
  100% {
    opacity: 0.3;
  }
  50% {
    opacity: 1;
  }
}

.chart-list {
  margin: 6px 0 8px;
  max-width: 720px;
}

.error-note {
  margin-top: 6px;
  font-size: 11px;
  color: #ff8f8f;
}
.usage-note {
  margin-top: 5px;
  font-size: 10px;
  color: #5f7f9f;
}

.typing {
  display: flex;
  gap: 5px;
  padding: 12px 16px;
  border-radius: 8px;
  background: rgba(12, 34, 64, 0.75);
  width: 70px;
  i {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #4fd1ff;
    animation: blink 1.2s infinite ease-in-out;
    &:nth-child(2) {
      animation-delay: 0.2s;
    }
    &:nth-child(3) {
      animation-delay: 0.4s;
    }
  }
}
@keyframes blink {
  0%,
  80%,
  100% {
    opacity: 0.25;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-3px);
  }
}

.composer {
  border-top: 1px solid rgba(79, 163, 255, 0.2);
  padding-top: 10px;
  textarea {
    width: 100%;
    resize: none;
    box-sizing: border-box;
    background: rgba(8, 26, 50, 0.9);
    border: 1px solid rgba(79, 163, 255, 0.3);
    border-radius: 8px;
    color: #d7e9ff;
    padding: 10px 12px;
    font-size: 13px;
    line-height: 1.6;
    outline: none;
    font-family: inherit;
    &:focus {
      border-color: rgba(79, 209, 255, 0.65);
      box-shadow: 0 0 10px rgba(79, 209, 255, 0.12);
    }
    &::placeholder {
      color: #5f7f9f;
    }
  }
  .composer-actions {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-top: 8px;
  }
  .composer-tip {
    font-size: 11px;
    color: #5f7f9f;
  }
  .composer-buttons {
    display: flex;
    gap: 8px;
  }
}

.side-column {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: calc(100vh - 170px);
  min-height: 620px;
}

.side-panel {
  flex: 1;
  min-height: 0;
  .side-inner {
    height: 100%;
    padding: 14px 16px;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    &::-webkit-scrollbar {
      width: 5px;
    }
    &::-webkit-scrollbar-thumb {
      background: rgba(79, 163, 255, 0.35);
      border-radius: 3px;
    }
  }
}

.side-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 10px;
  .side-title {
    font-size: 14px;
    color: #e3f1ff;
    &::before {
      content: "";
      display: inline-block;
      width: 3px;
      height: 12px;
      margin-right: 8px;
      background: #9b8cff;
      vertical-align: -2px;
    }
  }
  .side-tip {
    font-size: 11px;
    color: #6f90b5;
  }
}

.snapshot-kpis {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-bottom: 12px;
}
.snapshot-kpi {
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(79, 163, 255, 0.07);
  border: 1px solid rgba(79, 163, 255, 0.14);
  .kpi-label {
    font-size: 11px;
    color: #7fa8d4;
  }
  .kpi-value {
    margin-top: 4px;
    font-size: 17px;
    font-weight: 600;
    color: #4fd1ff;
  }
}

.side-block {
  margin-bottom: 14px;
  .side-block-title {
    font-size: 12px;
    color: #8fb6dd;
    margin-bottom: 8px;
  }
}

.bar-item {
  margin-bottom: 8px;
  .bar-top {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: #bcd9f5;
    margin-bottom: 3px;
  }
  .bar-track {
    height: 5px;
    border-radius: 3px;
    background: rgba(79, 163, 255, 0.12);
    overflow: hidden;
  }
  .bar-fill {
    height: 100%;
    border-radius: 3px;
    background: linear-gradient(90deg, #4fa3ff, #4fd1ff);
  }
}

.rank-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  font-size: 11px;
  color: #bcd9f5;
  .rank-index {
    flex: 0 0 18px;
    height: 18px;
    line-height: 18px;
    text-align: center;
    border-radius: 50%;
    background: rgba(79, 163, 255, 0.12);
    color: #7fa8d4;
    font-size: 10px;
    &.hot {
      background: rgba(247, 184, 75, 0.16);
      color: #f7b84b;
    }
  }
  .rank-name {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .rank-value {
    color: #4fd1ff;
    font-weight: 600;
  }
}

.sync-info {
  margin-top: auto;
  margin-bottom: 0;
  padding-top: 10px;
  border-top: 1px dashed rgba(79, 163, 255, 0.18);
  .sync-line {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: #7fa8d4;
    padding: 2px 0;
  }
}

.side-empty {
  font-size: 11px;
  color: #5f7f9f;
  padding: 6px 0;
}

.disclaimer {
  font-size: 11px;
  color: #5f7f9f;
  line-height: 1.6;
  padding: 0 4px;
  strong {
    color: #8fb6dd;
  }
}

@media (max-width: 1500px) {
  .aa-layout {
    grid-template-columns: minmax(0, 1fr) 300px;
  }
}

@media (max-width: 1200px) {
  .aa-layout {
    grid-template-columns: 1fr;
  }
  .chat-panel {
    height: 70vh;
  }
  .side-column {
    height: auto;
  }
  .side-panel {
    min-height: 420px;
  }
}
</style>

<style lang="less">
/* v-html 渲染的 Markdown 内容不带 scoped 属性 */
.ai-analyst .message-content {
  > :first-child {
    margin-top: 0;
  }
  > :last-child {
    margin-bottom: 0;
  }
  p {
    margin: 6px 0;
  }
  h1,
  h2,
  h3,
  h4 {
    color: #e3f1ff;
    margin: 10px 0 6px;
  }
  ul,
  ol {
    padding-left: 20px;
    margin: 6px 0;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    margin: 8px 0;
    font-size: 12px;
  }
  th,
  td {
    border: 1px solid rgba(79, 163, 255, 0.25);
    padding: 5px 8px;
    text-align: left;
  }
  th {
    background: rgba(79, 163, 255, 0.12);
  }
  code {
    background: rgba(79, 163, 255, 0.12);
    padding: 1px 5px;
    border-radius: 4px;
  }
  blockquote {
    margin: 8px 0;
    padding: 6px 12px;
    border-left: 3px solid rgba(79, 209, 255, 0.5);
    background: rgba(79, 209, 255, 0.06);
    color: #9fc0e0;
  }
}
</style>
