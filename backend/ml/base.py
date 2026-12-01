"""Predictor 抽象基类（Strategy 模式）。

所有预测模型（BERT / TextCNN / Baseline / Ensemble）必须实现本接口，
上层 Service 只依赖该抽象，不感知具体算法。
"""

from abc import ABC, abstractmethod
from typing import Dict, List, Optional


class Predictor(ABC):
    """统一的疾病预测器接口。"""

    #: 模型标识，对应 registry 注册名，如 "bert" / "textcnn" / "ensemble"
    name: str = "base"

    @abstractmethod
    def load(self) -> None:
        """加载模型权重与词表等资源。应设计为幂等、可重复调用。"""

    @abstractmethod
    def predict(self, text: str) -> Dict:
        """对症状文本做预测。

        Returns:
            {
              "disease": str,            # 预测疾病名
              "confidence": float,       # 置信度 0~1
              "probabilities": [         # 按概率降序
                  {"disease": str, "prob": float}, ...
              ],
              "model": str,              # 预测模型标识
              "advice": str,             # 建议文案
            }
        """

    @property
    def loaded(self) -> bool:
        """模型是否已加载（子类按需覆盖）。"""
        return True

    def top_k(self, text: str, k: int = 3) -> List[Dict]:
        """默认取 predict 结果的前 k 个概率项。"""
        result = self.predict(text)
        return result.get("probabilities", [])[:k]


def build_prediction(
    disease: str,
    confidence: float,
    probabilities: List[Dict],
    model: str,
    advice: Optional[str] = None,
) -> Dict:
    """统一构造预测结果 DTO，保证各 Predictor 返回结构一致。"""
    if advice is None:
        advice = (
            f"AI分析认为最可能的诊断是【{disease}】，建议完善相关检查。"
            if disease and disease not in ("无法判断", "特征不明显 / 未知")
            else "当前描述难以做出可信判断，建议补充更多症状细节或就医检查。"
        )
    return {
        "disease": disease,
        "confidence": float(confidence),
        "probabilities": probabilities,
        "model": model,
        "advice": advice,
    }
