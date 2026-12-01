"""WebSocket 启动适配层。

历史入口保留不变（``python websocket_chat.py``，端口 5001），
真正的协议与业务实现已迁移到 ``backend.realtime.socket_gateway``。
"""

import logging
import os

from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("websocket_chat")

from backend.realtime.socket_gateway import (  # noqa: E402
    app,
    socketio,
    start_cleanup_scheduler,
)


def main():
    host = os.getenv("WS_HOST", "0.0.0.0")
    port = int(os.getenv("WS_PORT", "5001"))
    debug = os.getenv("WS_DEBUG", "false").lower() in ("1", "true", "yes")

    start_cleanup_scheduler()
    logger.info("Starting WebSocket gateway on %s:%s (namespace: /ws/chat, /ws/data)", host, port)
    socketio.run(
        app,
        host=host,
        port=port,
        debug=debug,
        use_reloader=False,
        allow_unsafe_werkzeug=True,
    )


if __name__ == "__main__":
    main()
