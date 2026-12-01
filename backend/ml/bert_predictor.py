"""BERT 预测器：封装 machine/tree.py 的 MedicalAI（主模型）。"""

from typing import Dict, Optional

from backend.ml.base import Predictor, build_prediction


class BertPredictor(Predictor):
    """基于 bert-base-chinese 微调模型的预测器。"""

    name = "bert"

    def __init__(self):
        self._ai = None

    def load(self) -> None:
        if self._ai is not None:
            return
        from machine.tree import MedicalAI

        ai = MedicalAI()
        ai.load_model()  # FileNotFoundError 时向上抛，由 registry/接口层降级
        self._ai = ai

    @property
    def loaded(self) -> bool:
        return self._ai is not None and self._ai.model is not None

    def predict(self, text: str) -> Dict:
        if not self.loaded:
            raise RuntimeError("BERT 模型尚未加载")
        result = self._ai.predict(text)
        prediction = result.get("prediction", {})
        probabilities = prediction.get("probabilities") or []
        if not probabilities and prediction.get("disease"):
            probabilities = [
                {"disease": prediction["disease"], "prob": float(prediction.get("confidence", 0.0))}
            ]

        out = build_prediction(
            disease=prediction.get("disease", "无法判断"),
            confidence=float(prediction.get("confidence", 0.0)),
            probabilities=probabilities,
            model=self.name,
            advice=prediction.get("advice"),
        )
        # 相似病例仅供旧接口 /submitModel 使用，新接口忽略
        out["similar_cases"] = result.get("similar_cases", [])
        return out
