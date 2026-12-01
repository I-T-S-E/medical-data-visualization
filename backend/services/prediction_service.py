"""预测业务编排（任务(6)）。

Service 不依赖 flask.request / jsonify，只做校验与模型分发。
"""

import logging
from typing import Dict, Optional

from backend.ml.registry import model_registry

logger = logging.getLogger("prediction_service")

MIN_CONTENT_LEN = 2
MAX_CONTENT_LEN = 5000


class PredictionService:
    """多模型预测门面（Facade）。"""

    def predict(self, content: str, model: Optional[str] = None) -> Dict:
        """统一预测入口。

        Args:
            content: 症状描述文本
            model: bert / textcnn / baseline / ensemble；None 时取线上默认模型

        Returns:
            {disease, confidence, probabilities, model, advice}
        """
        text = (content or "").strip()
        if len(text) < MIN_CONTENT_LEN:
            return {
                "disease": "无法判断",
                "confidence": 0.0,
                "probabilities": [],
                "model": model or model_registry.default_name(),
                "advice": "您输入的描述太短，AI 无法提取有效特征。请尝试输入更详细的症状"
                          "（例如：头痛伴随恶心，持续了两天）。",
            }
        if len(text) > MAX_CONTENT_LEN:
            text = text[:MAX_CONTENT_LEN]

        predictor = model_registry.get(model)
        result = predictor.predict(text)
        logger.info("predict model=%s disease=%s conf=%.3f",
                    result.get("model"), result.get("disease"), result.get("confidence"))
        return result

    def available_models(self):
        return model_registry.names()

    def default_model(self) -> str:
        return model_registry.default_name()


prediction_service = PredictionService()
