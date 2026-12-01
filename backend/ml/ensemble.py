"""Soft-Voting 集成预测器：BERT + TextCNN 概率融合。

融合规则：
  1. 各成员模型输出按疾病名对齐的完整概率分布（缺失类别补 0）；
  2. 加权平均后重新归一化；
  3. 取最大概率类别为最终预测。

配置（.env，均可选）：
  ENSEMBLE_MEMBERS=bert,textcnn      # 成员模型，默认 bert,textcnn
  ENSEMBLE_WEIGHTS=0.6,0.4           # 与成员一一对应的权重，默认均分
"""

import os
from typing import Dict, List

from backend.ml.base import Predictor, build_prediction

DEFAULT_MEMBERS = ("bert", "textcnn")
CONFIDENCE_THRESHOLD = 0.45


def _parse_members() -> List[str]:
    raw = os.getenv("ENSEMBLE_MEMBERS", "").strip()
    members = [m.strip().lower() for m in raw.split(",") if m.strip()] if raw else list(
        DEFAULT_MEMBERS
    )
    return members


def _parse_weights(members: List[str]) -> List[float]:
    raw = os.getenv("ENSEMBLE_WEIGHTS", "").strip()
    try:
        weights = [float(w) for w in raw.split(",") if w.strip()] if raw else []
    except ValueError:
        weights = []
    if len(weights) != len(members) or sum(weights) <= 0:
        return [1.0 / len(members)] * len(members)
    total = sum(weights)
    return [w / total for w in weights]


class EnsemblePredictor(Predictor):
    """多模型概率融合（Strategy 组合）。"""

    name = "ensemble"

    def __init__(self):
        self._members: List[Predictor] = []
        self._weights: List[float] = []
        self._load_errors: Dict[str, str] = {}

    def load(self) -> None:
        if self._members:
            return
        from backend.ml.registry import model_registry

        member_names = _parse_members()
        self._weights = _parse_weights(member_names)
        members, weights, errors = [], [], {}
        for member_name in member_names:
            if member_name == self.name:
                continue  # 防止自引用
            try:
                predictor = model_registry.get(member_name)
                members.append(predictor)
            except Exception as exc:  # 成员缺失时降级为可用成员
                errors[member_name] = str(exc)
        if not members:
            raise RuntimeError(
                f"Ensemble 无可用成员: {errors}，请先训练 BERT / TextCNN 模型"
            )
        # 权重与实际加载成功的成员重新对齐
        if len(members) != len(self._weights):
            self._weights = [1.0 / len(members)] * len(members)
        else:
            # 过滤掉失败成员对应的权重
            ok_names = {m.name for m in members}
            aligned, kept = [], []
            for i, member_name in enumerate(member_names):
                if member_name in ok_names:
                    aligned.append(self._weights[i])
                    kept.append(member_name)
            if len(aligned) == len(members) and sum(aligned) > 0:
                total = sum(aligned)
                self._weights = [w / total for w in aligned]
            else:
                self._weights = [1.0 / len(members)] * len(members)
        self._members = members
        self._load_errors = errors

    @property
    def loaded(self) -> bool:
        return bool(self._members)

    def predict(self, text: str) -> Dict:
        if not self.loaded:
            raise RuntimeError("Ensemble 尚未加载任何成员模型")

        # 各成员概率按疾病名累加
        merged: Dict[str, float] = {}
        used_models = []
        for member, weight in zip(self._members, self._weights):
            result = member.predict(text)
            used_models.append(result.get("model", member.name))
            for item in result.get("probabilities", []):
                merged[item["disease"]] = merged.get(item["disease"], 0.0) + weight * float(
                    item.get("prob", 0.0)
                )

        total = sum(merged.values())
        if total <= 0:
            raise RuntimeError("Ensemble 融合概率异常（全为 0）")
        ranked = sorted(
            (
                {"disease": disease, "prob": prob / total}
                for disease, prob in merged.items()
            ),
            key=lambda x: -x["prob"],
        )
        top = ranked[0]
        disease = (
            top["disease"] if top["prob"] >= CONFIDENCE_THRESHOLD else "特征不明显 / 未知"
        )
        out = build_prediction(
            disease=disease,
            confidence=top["prob"],
            probabilities=ranked,
            model=f"ensemble({'+'.join(used_models)})",
        )
        out["members"] = used_models
        return out
