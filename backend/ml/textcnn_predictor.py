"""TextCNN 预测器：封装 machine/textcnn.py 训练的神经网络模型。"""

from typing import Dict, Optional

from backend.ml.base import Predictor, build_prediction

# 与 BERT 保持一致的置信度及格线
CONFIDENCE_THRESHOLD = 0.45


class TextCNNPredictor(Predictor):
    """字符级 TextCNN 文本分类预测器。"""

    name = "textcnn"

    def __init__(self, version: Optional[str] = None):
        self._version = version
        self._model = None
        self._vocab = None
        self._classes = None

    def load(self) -> None:
        if self._model is not None:
            return
        from machine.textcnn import load_bundle

        model, vocab, classes, _ = load_bundle(self._version)
        self._model = model
        self._vocab = vocab
        self._classes = classes

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def predict(self, text: str) -> Dict:
        if not self.loaded:
            raise RuntimeError("TextCNN 模型尚未加载")
        from machine.textcnn import predict_probs

        probs = predict_probs(self._model, self._vocab, text)
        ranked = sorted(
            (
                {"disease": str(cls), "prob": float(p)}
                for cls, p in zip(self._classes, probs)
            ),
            key=lambda x: -x["prob"],
        )
        top = ranked[0]
        if top["prob"] < CONFIDENCE_THRESHOLD:
            disease = "特征不明显 / 未知"
        else:
            disease = top["disease"]

        return build_prediction(
            disease=disease,
            confidence=top["prob"],
            probabilities=ranked,
            model=self.name,
        )
