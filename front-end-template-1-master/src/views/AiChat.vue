<template>
  <div class="ai-chat-modern">
    <!-- 左侧对话列表 -->
    <div class="sidebar-conversations" :class="{ hidden: !sidebarVisible }">
      <div class="sidebar-header">
        <h3>对话历史</h3>
        <button @click="createNewChat" class="new-chat-btn">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor">
            <path d="M12 5v14M5 12h14" stroke-width="2" stroke-linecap="round"/>
          </svg>
          新建对话
        </button>
      </div>

      <div class="conversations-list">
        <div v-for="conv in conversations"
             :key="conv.id"
             :class="['conversation-item', { active: currentConversationId === conv.id }]"
             @click="switchConversation(conv.id)">

          <div class="conv-info">
            <div v-if="editingId === conv.id" class="conv-edit">
              <input v-model="editingTitle"
                     @keyup.enter="saveTitle(conv.id)"
                     @keyup.esc="cancelEdit"
                     @blur="saveTitle(conv.id)"
                     class="edit-input"
                     ref="editInput"/>
            </div>
            <div v-else class="conv-title">{{ conv.title }}</div>
            <div class="conv-time">{{ formatDate(conv.updatedAt) }}</div>
          </div>

          <div class="conv-actions">
            <button @click.stop="startEdit(conv)" class="action-btn" title="重命名">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor">
                <path d="M11 4H4a2 2 0 00-2 2v14a2 2 0 002 2h14a2 2 0 002-2v-7" stroke-width="2"/>
                <path d="M18.5 2.5a2.121 2.121 0 013 3L12 15l-4 1 1-4 9.5-9.5z" stroke-width="2"/>
              </svg>
            </button>
            <button @click.stop="deleteConversation(conv.id)" class="action-btn delete" title="删除">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor">
                <path d="M3 6h18M8 6V4a2 2 0 012-2h4a2 2 0 012 2v2m3 0v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6h14z" stroke-width="2"/>
              </svg>
            </button>
          </div>
        </div>

        <div v-if="conversations.length === 0" class="no-conversations">
          暂无对话记录
        </div>
      </div>
    </div>

    <!-- 主聊天区域 -->
    <div class="main-chat-area">
      <div class="chat-header">
        <button @click="toggleSidebar" class="sidebar-toggle">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor">
            <path d="M3 12h18M3 6h18M3 18h18" stroke-width="2" stroke-linecap="round"/>
          </svg>
        </button>
        <div class="header-info">
          <h2>{{ currentConversation ? currentConversation.title : 'AI医疗助手' }}</h2>
          <span class="header-subtitle">基于 DeepSeek 的流式医疗咨询 · 会话历史服务端保存 30 天</span>
        </div>
        <div class="header-actions">
          <span
            :class="['llm-status', llmAvailable === true ? 'ready' : llmAvailable === false ? 'local' : 'unknown']"
          >
            {{ llmAvailable === true ? 'DeepSeek 已就绪' : llmAvailable === false ? '本地模式' : '检测中' }}
          </span>
          <button class="header-history-btn" @click="historyVisible = true">历史会话</button>
          <span :class="['connection-status', wsConnected ? 'connected' : 'disconnected']">
            <span class="status-dot"></span>
            {{ wsConnected ? '已连接' : '未连接' }}
          </span>
        </div>
      </div>

      <div class="chat-content">
        <!-- 欢迎界面 -->
        <div v-if="!currentMessages.length" class="welcome-screen">
          <div class="welcome-icon">
            <img src="../assets/doctor-avatar.svg" alt="AI助手" @error="handleImageError">
          </div>
          <h3>您好，我是AI医疗助手</h3>
          <p>我可以为您提供医疗健康咨询、症状分析、用药注意事项等服务</p>

          <div class="quick-prompts">
            <h4>快速开始</h4>
            <div class="prompt-grid">
              <div class="prompt-card" @click="quickStart('最近感冒了，该如何治疗？')">
                <span class="prompt-icon">🤧</span>
                <span>感冒治疗</span>
              </div>
              <div class="prompt-card" @click="quickStart('高血压患者日常饮食注意事项')">
                <span class="prompt-icon">🩺</span>
                <span>高血压饮食</span>
              </div>
              <div class="prompt-card" @click="quickStart('如何看懂体检报告？')">
                <span class="prompt-icon">📋</span>
                <span>体检报告解读</span>
              </div>
              <div class="prompt-card" @click="quickStart('儿童发烧应急处理方法')">
                <span class="prompt-icon">👶</span>
                <span>儿童发烧</span>
              </div>
            </div>
          </div>
        </div>

        <!-- 消息列表 -->
        <div v-else class="messages-container" ref="messagesContainer">
          <div v-for="(message, index) in currentMessages" :key="message.messageId || index" class="message-wrapper">
            <div :class="['message-row', message.role]">
              <div class="message-avatar">
                <img v-if="message.role === 'assistant'" src="../assets/doctor-avatar.svg" alt="助手" @error="handleImageError">
                <div v-else class="user-icon">用</div>
              </div>
              <div class="message-body">
                <div class="message-header">
                  <span class="message-author">{{ message.role === 'assistant' ? 'AI医疗助手' : '您' }}</span>
                  <span class="message-time">{{ message.time }}</span>
                  <span v-if="message.status === 'streaming' && message.messageId === currentAssistantId" class="streaming-tag">生成中</span>
                </div>
                <div class="message-content" v-html="formatMessage(message.content)"></div>
              </div>
            </div>
          </div>

          <!-- 加载中 -->
          <div v-if="isLoading && !hasStreamingMessage" class="message-wrapper">
            <div class="message-row assistant">
              <div class="message-avatar">
                <img src="../assets/doctor-avatar.svg" alt="助手" @error="handleImageError">
              </div>
              <div class="message-body">
                <div class="message-header">
                  <span class="message-author">AI医疗助手</span>
                </div>
                <div class="typing-animation">
                  <span></span>
                  <span></span>
                  <span></span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 输入区域 -->
      <div class="chat-input-area">
        <div class="input-container">
          <textarea
            v-model="inputMessage"
            @keydown.enter.prevent="handleEnterKey"
            placeholder="输入您的问题..."
            class="chat-input"
            :disabled="isLoading"
            rows="1"
            ref="chatInput"
          ></textarea>
          <button @click="sendMessage"
                  :disabled="!inputMessage.trim() || isLoading"
                  class="send-btn">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor">
              <path d="M22 2L11 13M22 2L15 22L11 13L2 9L22 2Z" stroke-width="2" stroke-linecap="round"/>
            </svg>
          </button>
        </div>
        <div class="input-tips">
          <span>Shift + Enter 换行 | Enter 发送</span>
          <button v-if="isLoading" class="stop-btn" :disabled="stopping" @click="stopGeneration">
            {{ stopping ? '正在停止…' : '停止生成' }}
          </button>
        </div>
      </div>
    </div>

    <session-history
      :visible="historyVisible"
      mode="general"
      :client-id="clientId"
      :current-session-id="currentConversationId"
      :api-base="wsBaseUrl()"
      @select="restoreSession"
      @deleted="handleSessionDeleted"
      @close="historyVisible = false"
    />
  </div>
</template>

<script>
import io from 'socket.io-client';
import { marked } from 'marked';
import SessionHistory from '@/components/SessionHistory.vue';

const CLIENT_KEY = 'ai_chat_client_id_v2';
const CONVERSATIONS_KEY = 'ai_chat_conversations';
const CURRENT_KEY = 'ai_chat_current_id';

function randomId(prefix) {
  return prefix + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
}

export default {
  name: 'AiChat',
  components: { SessionHistory },
  data() {
    return {
      conversations: [],
      currentConversationId: null,
      inputMessage: '',
      isLoading: false,
      stopping: false,
      socket: null,
      wsConnected: false,
      editingId: null,
      editingTitle: '',
      sidebarVisible: true,
      clientId: '',
      currentAssistantId: null,
      historyVisible: false,
      llmAvailable: null,
      healthTimer: null
    }
  },

  computed: {
    currentConversation() {
      return this.conversations.find(c => c.id === this.currentConversationId);
    },
    currentMessages() {
      return this.currentConversation ? this.currentConversation.messages : [];
    },
    hasStreamingMessage() {
      return this.currentMessages.some(m => m.role === 'assistant' && m.status === 'streaming');
    }
  },

  mounted() {
    this.clientId = this.ensureClientId();
    this.loadConversations();

    const shared = this.sharedSessionId();
    if (shared) {
      const existing = this.conversations.find(c => c.id === shared);
      if (existing) {
        this.currentConversationId = shared;
      } else {
        this.conversations.unshift({
          id: shared,
          title: '共享会话',
          messages: [],
          createdAt: new Date().toISOString(),
          updatedAt: new Date().toISOString()
        });
        this.currentConversationId = shared;
      }
    }

    if (this.conversations.length === 0) {
      this.createNewChat();
    } else if (!this.currentConversationId) {
      this.currentConversationId = this.conversations[0].id;
    }

    this.connectWebSocket();
    this.checkHealth();
    this.healthTimer = setInterval(this.checkHealth, 60000);
  },

  beforeDestroy() {
    if (this.healthTimer) clearInterval(this.healthTimer);
    if (this.socket) {
      this.socket.disconnect();
      this.socket = null;
    }
  },

  methods: {
    ensureClientId() {
      let id = '';
      try {
        id = localStorage.getItem(CLIENT_KEY) || '';
      } catch (e) {
        id = '';
      }
      if (!id) {
        id = randomId('c_');
        try {
          localStorage.setItem(CLIENT_KEY, id);
        } catch (e) {
          // ignore
        }
      }
      return id;
    },
    sharedSessionId() {
      try {
        const params = new URLSearchParams(window.location.search);
        return params.get('session');
      } catch (e) {
        return null;
      }
    },
    generateId() {
      return randomId('s_');
    },

    createNewChat() {
      const newConversation = {
        id: this.generateId(),
        title: '新对话',
        messages: [],
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString()
      };

      this.conversations.unshift(newConversation);
      this.currentConversationId = newConversation.id;
      this.currentAssistantId = null;
      this.isLoading = false;
      this.saveConversations();
      this.syncUrlSession(newConversation.id);
      this.sendJoin();

      this.$nextTick(() => {
        if (this.$refs.chatInput) this.$refs.chatInput.focus();
      });
    },

    switchConversation(id) {
      if (id === this.currentConversationId) return;
      if (this.isLoading && this.socket && this.wsConnected) {
        this.socket.emit('stop', { sessionId: this.currentConversationId });
      }
      this.currentConversationId = id;
      this.currentAssistantId = null;
      this.isLoading = false;
      this.stopping = false;
      this.saveConversations();
      this.syncUrlSession(id);
      this.sendJoin();
      this.$nextTick(this.scrollToBottom);
    },

    deleteConversation(id) {
      if (!confirm('确定要删除这个对话吗？服务端历史也会删除。')) return;
      this.deleteSessionRemote(id);
      const index = this.conversations.findIndex(c => c.id === id);
      if (index > -1) {
        this.conversations.splice(index, 1);
        if (this.currentConversationId === id) {
          if (this.conversations.length > 0) {
            this.currentConversationId = this.conversations[0].id;
            this.syncUrlSession(this.currentConversationId);
            this.sendJoin();
          } else {
            this.createNewChat();
          }
        }
        this.saveConversations();
      }
    },

    startEdit(conversation) {
      this.editingId = conversation.id;
      this.editingTitle = conversation.title;
      this.$nextTick(() => {
        if (this.$refs.editInput && this.$refs.editInput[0]) {
          this.$refs.editInput[0].focus();
          this.$refs.editInput[0].select();
        }
      });
    },

    saveTitle(id) {
      const conversation = this.conversations.find(c => c.id === id);
      if (conversation && this.editingTitle.trim()) {
        conversation.title = this.editingTitle.trim();
        conversation.updatedAt = new Date().toISOString();
        this.saveConversations();
        this.renameSessionRemote(id, conversation.title);
      }
      this.cancelEdit();
    },

    cancelEdit() {
      this.editingId = null;
      this.editingTitle = '';
    },

    toggleSidebar() {
      this.sidebarVisible = !this.sidebarVisible;
    },

    wsBaseUrl() {
      if (process.env.VUE_APP_WS_URL) return process.env.VUE_APP_WS_URL;
      return 'http://' + window.location.hostname + ':5001';
    },

    async checkHealth() {
      try {
        const res = await fetch(this.wsBaseUrl() + '/api/chat/health');
        const body = await res.json();
        if (body.code === 200 && body.data) {
          this.llmAvailable = !!body.data.llmAvailable;
        }
      } catch (e) {
        this.llmAvailable = null;
      }
    },

    syncUrlSession(sessionId) {
      try {
        const url = new URL(window.location.href);
        url.searchParams.set('session', sessionId);
        window.history.replaceState({}, '', url.toString());
      } catch (e) {
        // ignore
      }
    },

    restoreSession(sessionId) {
      if (!sessionId || sessionId === this.currentConversationId) return;
      if (this.isLoading && this.socket && this.wsConnected) {
        this.socket.emit('stop', { sessionId: this.currentConversationId });
      }
      let conversation = this.conversations.find(c => c.id === sessionId);
      if (!conversation) {
        conversation = {
          id: sessionId,
          title: '恢复的会话',
          messages: [],
          createdAt: new Date().toISOString(),
          updatedAt: new Date().toISOString()
        };
        this.conversations.unshift(conversation);
      }
      this.currentConversationId = sessionId;
      this.currentAssistantId = null;
      this.isLoading = false;
      this.stopping = false;
      this.saveConversations();
      this.syncUrlSession(sessionId);
      this.sendJoin();
      this.$message.success('正在恢复会话 ' + sessionId.slice(-8));
    },

    handleSessionDeleted(sessionId) {
      const index = this.conversations.findIndex(c => c.id === sessionId);
      if (index > -1) this.conversations.splice(index, 1);
      if (this.currentConversationId === sessionId) {
        if (this.conversations.length > 0) {
          this.currentConversationId = this.conversations[0].id;
          this.syncUrlSession(this.currentConversationId);
          this.sendJoin();
        } else {
          this.createNewChat();
        }
      }
      this.saveConversations();
    },

    connectWebSocket() {
      this.socket = io(this.wsBaseUrl() + '/ws/chat', {
        path: '/socket.io/',
        transports: ['websocket', 'polling'],
        reconnection: true,
        reconnectionDelay: 1500,
        reconnectionAttempts: Infinity
      });

      this.socket.on('connect', () => {
        this.wsConnected = true;
        this.sendJoin();
      });

      this.socket.on('connected', () => {
        this.wsConnected = true;
      });

      this.socket.on('session', (data) => {
        if (!data || !data.session) return;
        const sessionId = data.session.sessionId;
        const conversation = this.conversations.find(c => c.id === sessionId);
        if (!conversation) return;
        const isCurrent = sessionId === this.currentConversationId;
        const serverMessages = (data.messages || []).map(this.mapServerMessage);
        // 兼容升级前仅存 localStorage 的旧对话：服务端为空时保留本地展示
        if (serverMessages.length || !conversation.messages.length) {
          conversation.messages = serverMessages;
        }
        if (data.session.title && data.session.title !== '新对话') {
          conversation.title = data.session.title;
        }
        conversation.updatedAt = data.session.updatedAt || new Date().toISOString();
        if (isCurrent) {
          this.currentAssistantId = null;
          if (data.active && data.pending && data.pending.length) {
            const pending = data.pending[data.pending.length - 1];
            this.currentAssistantId = pending.messageId;
            this.isLoading = true;
          } else {
            this.isLoading = false;
          }
        }
        this.saveConversations();
        if (isCurrent) this.$nextTick(this.scrollToBottom);
      });

      this.socket.on('delta', (data) => {
        if (!data) return;
        if (data.sessionId && data.sessionId !== this.currentConversationId) return;
        const conversation = this.currentConversation;
        if (!conversation) return;
        let message = conversation.messages.find(m => m.messageId === data.messageId);
        if (data.start) {
          if (message) {
            message.content = '';
            message.status = 'streaming';
          } else {
            message = this.createStreamingMessage(data.messageId);
            conversation.messages.push(message);
          }
          this.currentAssistantId = data.messageId;
          this.isLoading = true;
        } else if (data.content) {
          if (!message) {
            message = this.createStreamingMessage(data.messageId);
            conversation.messages.push(message);
          }
          message.content = (message.content || '') + data.content;
          message.status = 'streaming';
          this.currentAssistantId = data.messageId;
          this.isLoading = true;
        }
        conversation.updatedAt = new Date().toISOString();
        this.$nextTick(this.scrollToBottom);
      });

      this.socket.on('done', (data) => {
        if (!data) return;
        if (data.sessionId && data.sessionId !== this.currentConversationId) return;
        const conversation = this.currentConversation;
        if (conversation) {
          const message = conversation.messages.find(m => m.messageId === data.messageId);
          if (message) {
            message.status = data.stopped ? 'stopped' : 'done';
            message.usage = data.usage || {};
          }
          conversation.updatedAt = new Date().toISOString();
        }
        this.isLoading = false;
        this.stopping = false;
        this.currentAssistantId = null;
        this.saveConversations();
        this.$nextTick(this.scrollToBottom);
      });

      this.socket.on('error', (data) => {
        if (!data) return;
        if (data.sessionId && data.sessionId !== this.currentConversationId) return;
        this.$message({ type: 'warning', message: data.message || 'AI 服务异常', duration: 5000 });
        if (['RATE_LIMITED', 'SESSION_BUSY', 'SERVER_BUSY', 'INVALID_INPUT', 'CHAT_FAILED', 'JOIN_FAILED', 'NOT_GENERATING'].includes(data.code)) {
          this.isLoading = false;
          this.stopping = false;
        }
      });

      this.socket.on('disconnect', () => {
        this.wsConnected = false;
      });

      this.socket.on('connect_error', () => {
        this.wsConnected = false;
      });
    },

    sendJoin() {
      if (!this.socket || !this.socket.connected || !this.currentConversationId) return;
      this.socket.emit('join', {
        sessionId: this.currentConversationId,
        clientId: this.clientId,
        mode: 'general',
        context: {}
      });
    },

    mapServerMessage(message) {
      return {
        messageId: message.messageId,
        role: message.role,
        content: message.content || '',
        status: message.status || 'done',
        usage: message.usage || {},
        time: this.formatClock(message.createdAt)
      };
    },

    createStreamingMessage(messageId) {
      return {
        messageId: messageId,
        role: 'assistant',
        content: '',
        status: 'streaming',
        usage: {},
        time: this.getCurrentTime()
      };
    },

    sendMessage() {
      if (!this.inputMessage.trim() || this.isLoading) return;

      if (!this.wsConnected) {
        if (this.$message) this.$message.warning('连接未建立，请稍后重试');
        return;
      }
      if (!this.currentConversation) return;

      const content = this.inputMessage.trim();
      this.currentConversation.messages.push({
        messageId: randomId('m_'),
        role: 'user',
        content: content,
        status: 'done',
        time: this.getCurrentTime()
      });

      if (this.currentConversation.messages.length === 1) {
        this.currentConversation.title = content.substring(0, 30) + (content.length > 30 ? '...' : '');
      }
      this.currentConversation.updatedAt = new Date().toISOString();
      this.saveConversations();

      this.socket.emit('message', {
        sessionId: this.currentConversationId,
        content: content,
        mode: 'general',
        clientId: this.clientId
      });

      this.inputMessage = '';
      this.isLoading = true;
      this.stopping = false;
      this.currentAssistantId = null;
      this.$nextTick(this.scrollToBottom);
    },

    stopGeneration() {
      if (!this.socket || !this.wsConnected) return;
      this.stopping = true;
      this.socket.emit('stop', {
        sessionId: this.currentConversationId,
        messageId: this.currentAssistantId
      });
    },

    quickStart(prompt) {
      this.inputMessage = prompt;
      this.sendMessage();
    },

    handleEnterKey(event) {
      if (!event.shiftKey) {
        this.sendMessage();
      } else {
        const start = event.target.selectionStart;
        const end = event.target.selectionEnd;
        const value = event.target.value;
        this.inputMessage = value.substring(0, start) + '\n' + value.substring(end);
        this.$nextTick(() => {
          event.target.selectionStart = event.target.selectionEnd = start + 1;
        });
      }
    },

    formatMessage(content) {
      try {
        marked.setOptions({
          breaks: true,
          gfm: true,
          headerIds: false,
          mangle: false
        });
        const html = marked.parse(content || '');
        return this.sanitizeHtml(html);
      } catch (error) {
        console.error('Markdown解析失败:', error);
        return String(content || '').replace(/\n/g, '<br>');
      }
    },

    sanitizeHtml(html) {
      const div = document.createElement('div');
      div.innerHTML = html;
      div.querySelectorAll('script,iframe,object,embed,style,link,meta,form').forEach(node => node.remove());
      div.querySelectorAll('*').forEach(node => {
        Array.from(node.attributes || []).forEach(attr => {
          const name = attr.name.toLowerCase();
          const value = String(attr.value || '');
          if (name.startsWith('on') || (['href', 'src', 'xlink:href'].includes(name) && /^\s*javascript:/i.test(value))) {
            node.removeAttribute(attr.name);
          }
        });
      });
      return div.innerHTML;
    },

    saveConversations() {
      try {
        const conversationsToSave = this.conversations.slice(0, 20).map(conv => ({
          ...conv,
          messages: conv.messages.slice(-100)
        }));
        localStorage.setItem(CONVERSATIONS_KEY, JSON.stringify(conversationsToSave));
        localStorage.setItem(CURRENT_KEY, this.currentConversationId);
      } catch (error) {
        console.error('保存对话失败:', error);
      }
    },

    loadConversations() {
      try {
        const saved = localStorage.getItem(CONVERSATIONS_KEY);
        const currentId = localStorage.getItem(CURRENT_KEY);

        if (saved) {
          this.conversations = JSON.parse(saved);
          const thirtyDaysAgo = new Date();
          thirtyDaysAgo.setDate(thirtyDaysAgo.getDate() - 30);
          this.conversations = this.conversations.filter(conv => {
            const updated = conv.updatedAt ? new Date(conv.updatedAt) : new Date();
            return updated > thirtyDaysAgo;
          });
          if (currentId && this.conversations.find(c => c.id === currentId)) {
            this.currentConversationId = currentId;
          }
        }
      } catch (error) {
        console.error('加载对话失败:', error);
        this.conversations = [];
      }
    },

    async deleteSessionRemote(sessionId) {
      try {
        await fetch(this.wsBaseUrl() + '/api/chat/sessions/' + sessionId, { method: 'DELETE' });
      } catch (e) {
        // ignore
      }
    },

    async renameSessionRemote(sessionId, title) {
      try {
        await fetch(this.wsBaseUrl() + '/api/chat/sessions/' + sessionId, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title: title })
        });
      } catch (e) {
        // ignore
      }
    },

    getCurrentTime() {
      const now = new Date();
      return `${now.getHours().toString().padStart(2, '0')}:${now.getMinutes().toString().padStart(2, '0')}`;
    },

    formatClock(value) {
      if (!value) return this.getCurrentTime();
      const date = new Date(value);
      if (isNaN(date.getTime())) return String(value).slice(11, 16);
      return `${date.getHours().toString().padStart(2, '0')}:${date.getMinutes().toString().padStart(2, '0')}`;
    },

    formatDate(dateStr) {
      const date = new Date(dateStr);
      if (isNaN(date.getTime())) return '';
      const now = new Date();
      const diff = now - date;
      const days = Math.floor(diff / (1000 * 60 * 60 * 24));

      if (days === 0) {
        return '今天 ' + this.getCurrentTime();
      } else if (days === 1) {
        return '昨天';
      } else if (days < 7) {
        return `${days}天前`;
      } else {
        return `${date.getMonth() + 1}/${date.getDate()}`;
      }
    },

    scrollToBottom() {
      const container = this.$refs.messagesContainer;
      if (container) container.scrollTop = container.scrollHeight;
    },

    handleImageError(event) {
      event.target.src = 'data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iODAiIGhlaWdodD0iODAiIHZpZXdCb3g9IjAgMCA4MCA4MCIgZmlsbD0ibm9uZSIgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIj4KPGNpcmNsZSBjeD0iNDAiIGN5PSI0MCIgcj0iNDAiIGZpbGw9IiM2MzY3ZjEiLz4KPHBhdGggZD0iTTQwIDI1QzQ0Ljk3MDYgMjUgNDkgMjkuMDI5NCA0OSAzNEM0OSAzOC45NzA2IDQ0Ljk3MDYgNDMgNDAgNDNDMzUuMDI5NCA0MyAzMSAzOC45NzA2IDMxIDM0QzMxIDI5LjAyOTQgMzUuMDI5NCAyNSA0MCAyNVoiIGZpbGw9IndoaXRlIi8+CjxwYXRoIGQ9Ik0yNSA1NUMyNSA0OS40NzcyIDI5LjQ3NzIgNDUgMzUgNDVINDVDNTAuNTIyOCA0NSA1NSA0OS40NzcyIDU1IDU1VjYwSDI1VjU1WiIgZmlsbD0id2hpdGUiLz4KPC9zdmc+';
    }
  }
}
</script>

<style scoped>
@import './AiChatModern.css';
</style>
