"""多模型预测 API（任务(6)）：POST /api/v1/predict"""

import logging

from flask import Blueprint, jsonify, request

from backend.services.prediction_service import prediction_service

logger = logging.getLogger("prediction_api")

prediction_bp = Blueprint("prediction_v1", __name__, url_prefix="/api/v1")


def _ok(data):
    return jsonify({"message": "success", "code": 200, "data": data})


def _err(message, status=500):
    return (
        jsonify({"message": "error", "code": status, "data": {"error": str(message)}}),
        status,
    )


@prediction_bp.route("/predict", methods=["POST"])
def predict():
    """多模型预测。

    入参: {"content": "症状描述", "model": "bert|textcnn|baseline|ensemble"}
          model 可省略，省略时使用线上默认模型（默认 ensemble）。
    出参 data: {disease, confidence, probabilities, model, advice}
    """
    try:
        body = request.get_json(force=True, silent=True) or {}
        content = (body.get("content") or body.get("text") or "").strip()
        model = (body.get("model") or "").strip() or None

        if not content:
            return _err("症状文本不能为空", 400)
        if model and model.lower() not in prediction_service.available_models():
            return _err(
                f"未知模型: {model}，可选 {prediction_service.available_models()}", 400
            )

        result = prediction_service.predict(content, model)
        return _ok(result)
    except KeyError as exc:
        return _err(exc, 400)
    except FileNotFoundError as exc:
        return _err(f"模型文件缺失: {exc}", 503)
    except Exception as exc:
        logger.exception("预测失败")
        return _err(exc, 500)


@prediction_bp.route("/predict/models", methods=["GET"])
def list_predict_models():
    """当前进程可用的预测模型名（registry 注册表）。"""
    try:
        return _ok({
            "models": prediction_service.available_models(),
            "default": prediction_service.default_model(),
        })
    except Exception as exc:
        return _err(exc, 500)
