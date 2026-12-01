"""Baseline 预测器：封装 spiders/model_trainer.py 的 TF-IDF + RandomForest。"""

from typing import Dict

from backend.ml.base import Predictor, build_prediction


class BaselinePredictor(Predictor):
    """传统机器学习基线（可解释、推理快）。"""

    name = "baseline"

    def __init__(self):
        self._trainer = None

    def load(self) -> None:
        if self._trainer is not None:
            return
        from spiders.model_trainer import ModelTrainer

        trainer = ModelTrainer()
        if not trainer.load_model():
            raise FileNotFoundError(
                "Baseline 模型文件缺失，请先运行: python spiders/model_trainer.py"
            )
        self._trainer = trainer

    @property
    def loaded(self) -> bool:
        return self._trainer is not None and self._trainer.model is not None

    def predict(self, text: str) -> Dict:
        if not self.loaded:
            raise RuntimeError("Baseline 模型尚未加载")
        result = self._trainer.predict(symptoms_text=text)
        probabilities = result.get("probabilities") or []
        disease = result.get("predicted_disease", "无法判断")
        confidence = probabilities[0]["prob"] if probabilities else 0.0

        return build_prediction(
            disease=disease,
            confidence=float(confidence),
            probabilities=probabilities,
            model=self.name,
        )
