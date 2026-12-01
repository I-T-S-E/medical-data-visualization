<template>
  <el-dialog
    :visible="visible"
    width="620px"
    custom-class="session-history-dialog"
    title="历史会话"
    append-to-body
    @close="$emit('close')"
  >
    <div class="sh-body">
      <div class="sh-toolbar">
        <el-checkbox v-model="showAll" @change="load">显示全部设备会话</el-checkbox>
        <div class="sh-restore">
          <el-input
            v-model="sessionInput"
            size="mini"
            placeholder="粘贴会话 ID 恢复"
            @keyup.enter.native="restoreById"
          />
          <el-button size="mini" type="primary" @click="restoreById">恢复</el-button>
        </div>
      </div>

      <div v-if="error" class="sh-error">{{ error }}</div>

      <div v-loading="loading" class="sh-list">
        <div
          v-for="session in sessions"
          :key="session.sessionId"
          :class="['sh-item', session.sessionId === currentSessionId ? 'current' : '']"
          @click="select(session)"
        >
          <div class="sh-item-top">
            <span class="sh-title">{{ session.title || "新对话" }}</span>
            <span class="sh-badge">{{ modeLabel(session.mode) }}</span>
            <span v-if="session.sessionId === currentSessionId" class="sh-current">当前</span>
            <button class="sh-delete" title="删除会话" @click.stop="remove(session)">删除</button>
          </div>
          <div class="sh-meta">
            <span>{{ formatTime(session.updatedAt) }}</span>
            <span>{{ session.messageCount || 0 }} 条消息</span>
            <span class="sh-id">{{ shortId(session.sessionId) }}</span>
          </div>
          <div v-if="session.lastMessage" class="sh-preview">{{ session.lastMessage }}</div>
        </div>
        <div v-if="!loading && !sessions.length" class="sh-empty">暂无历史会话</div>
      </div>
    </div>
  </el-dialog>
</template>

<script>
export default {
  name: "SessionHistory",
  props: {
    visible: { type: Boolean, default: false },
    mode: { type: String, default: "analyst" },
    clientId: { type: String, default: "" },
    currentSessionId: { type: String, default: "" },
    apiBase: { type: String, required: true },
  },
  data() {
    return {
      loading: false,
      sessions: [],
      showAll: false,
      sessionInput: "",
      error: "",
    };
  },
  watch: {
    visible(value) {
      if (value) this.load();
    },
  },
  methods: {
    async load() {
      this.loading = true;
      this.error = "";
      try {
        const params = new URLSearchParams();
        params.set("limit", "50");
        if (this.mode) params.set("mode", this.mode);
        if (!this.showAll && this.clientId) params.set("clientId", this.clientId);
        const res = await fetch(this.apiBase + "/api/chat/sessions?" + params.toString());
        const body = await res.json();
        if (body.code === 200) {
          this.sessions = body.data || [];
        } else {
          this.error = body.message || "加载失败";
        }
      } catch (e) {
        this.error = "无法连接会话服务，请确认 WebSocket 服务已启动";
      } finally {
        this.loading = false;
      }
    },
    select(session) {
      this.$emit("select", session.sessionId);
      this.$emit("close");
    },
    restoreById() {
      const value = (this.sessionInput || "").trim();
      if (!value) return;
      this.$emit("select", value);
      this.$emit("close");
    },
    remove(session) {
      this.$confirm("确认删除该会话？服务端聊天记录将一并删除。", "删除会话", {
        confirmButtonText: "删除",
        cancelButtonText: "取消",
        type: "warning",
      })
        .then(async () => {
          try {
            await fetch(
              this.apiBase + "/api/chat/sessions/" + session.sessionId,
              { method: "DELETE" }
            );
            this.$emit("deleted", session.sessionId);
            await this.load();
            this.$message.success("会话已删除");
          } catch (e) {
            this.$message.error("删除失败，请稍后重试");
          }
        })
        .catch(() => {});
    },
    modeLabel(mode) {
      return mode === "analyst" ? "数据分析" : "医疗问答";
    },
    shortId(id) {
      if (!id) return "-";
      return id.length > 14 ? id.slice(0, 6) + "…" + id.slice(-4) : id;
    },
    formatTime(value) {
      if (!value) return "-";
      const date = new Date(value);
      if (isNaN(date.getTime())) return String(value);
      const now = new Date();
      const diff = now - date;
      if (diff < 60 * 1000) return "刚刚";
      if (diff < 60 * 60 * 1000) return Math.floor(diff / 60000) + " 分钟前";
      if (diff < 24 * 60 * 60 * 1000) return Math.floor(diff / 3600000) + " 小时前";
      return (
        date.getFullYear() +
        "-" +
        (date.getMonth() + 1).toString().padStart(2, "0") +
        "-" +
        date.getDate().toString().padStart(2, "0") +
        " " +
        date.getHours().toString().padStart(2, "0") +
        ":" +
        date.getMinutes().toString().padStart(2, "0")
      );
    },
  },
};
</script>

<style lang="less">
.session-history-dialog {
  background: #0b2140 !important;
  border: 1px solid rgba(79, 163, 255, 0.35);
  border-radius: 10px;
  .el-dialog__header {
    border-bottom: 1px solid rgba(79, 163, 255, 0.18);
  }
  .el-dialog__title {
    color: #e3f1ff;
    font-size: 15px;
  }
  .el-dialog__headerbtn .el-dialog__close {
    color: #8fb6dd;
  }
  .el-dialog__body {
    padding: 14px 18px 18px;
  }
  .el-input__inner {
    background: rgba(8, 26, 50, 0.9);
    border-color: rgba(79, 163, 255, 0.3);
    color: #d7e9ff;
  }
  .el-checkbox__label {
    color: #8fb6dd;
    font-size: 12px;
  }
  .el-checkbox__input.is-checked .el-checkbox__inner {
    background-color: #4fa3ff;
    border-color: #4fa3ff;
  }
}

.session-history-dialog .sh-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.session-history-dialog .sh-restore {
  display: flex;
  gap: 8px;
  width: 260px;
}

.session-history-dialog .sh-list {
  max-height: 460px;
  overflow-y: auto;
  min-height: 120px;
}

.session-history-dialog .sh-item {
  padding: 10px 12px;
  margin-bottom: 8px;
  border-radius: 8px;
  border: 1px solid rgba(79, 163, 255, 0.18);
  background: rgba(12, 34, 64, 0.6);
  cursor: pointer;
  transition: all 0.2s;
}

.session-history-dialog .sh-item:hover {
  border-color: rgba(79, 209, 255, 0.55);
  background: rgba(20, 48, 86, 0.75);
}

.session-history-dialog .sh-item.current {
  border-color: rgba(55, 226, 196, 0.55);
}

.session-history-dialog .sh-item-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.session-history-dialog .sh-title {
  color: #e3f1ff;
  font-size: 13px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 360px;
}

.session-history-dialog .sh-badge {
  font-size: 10px;
  padding: 1px 7px;
  border-radius: 8px;
  color: #8fb6dd;
  background: rgba(79, 163, 255, 0.12);
}

.session-history-dialog .sh-current {
  font-size: 10px;
  color: #37e2c4;
}

.session-history-dialog .sh-delete {
  margin-left: auto;
  border: 1px solid rgba(255, 122, 122, 0.3);
  background: rgba(255, 122, 122, 0.08);
  color: #ff9b9b;
  border-radius: 10px;
  padding: 2px 8px;
  font-size: 10px;
  cursor: pointer;
}

.session-history-dialog .sh-delete:hover {
  background: rgba(255, 122, 122, 0.2);
}

.session-history-dialog .sh-meta {
  display: flex;
  gap: 12px;
  margin-top: 5px;
  font-size: 11px;
  color: #6f90b5;
}

.session-history-dialog .sh-id {
  margin-left: auto;
  font-family: Consolas, Monaco, monospace;
}

.session-history-dialog .sh-preview {
  margin-top: 6px;
  font-size: 11px;
  color: #8fb6dd;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.session-history-dialog .sh-empty,
.session-history-dialog .sh-error {
  text-align: center;
  padding: 26px 0;
  font-size: 12px;
  color: #6f90b5;
}

.session-history-dialog .sh-error {
  color: #ff8f8f;
}
</style>
