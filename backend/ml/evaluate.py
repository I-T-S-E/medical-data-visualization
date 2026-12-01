"""模型评估与注册（任务(6) Step5）。

对已加载的 Predictor 在同一测试集上计算：
  accuracy / macro-F1 / 各类别 P/R/F1 / 混淆矩阵 / 平均推理延迟

并将指标写入 model_versions / model_metrics。

用法：
    python -m backend.ml.evaluate                       # 评估 bert,textcnn,baseline
    python -m backend.ml.evaluate --models textcnn      # 只评估指定模型
    python -m backend.ml.evaluate --sample 500          # 控制测试样本数
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

# 保证以 python -m backend.ml.evaluate 运行时项目根在 sys.path
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

RANDOM_SEED = 42
DEFAULT_SAMPLE = 1000


def load_test_data(sample: int = DEFAULT_SAMPLE) -> Tuple[List[str], List[str]]:
    """从 MySQL 取评估数据（固定随机种子保证可复现）。"""
    import pandas as pd
    from sqlalchemy import create_engine, text

    from utils.db_config import get_sqlalchemy_url

    engine = create_engine(get_sqlalchemy_url())
    with engine.connect() as conn:
        df = pd.read_sql(
            text(
                "SELECT type, content FROM cases "
                "WHERE content IS NOT NULL AND content != '' "
                "AND type IS NOT NULL AND type NOT IN ('类型', '未知')"
            ),
            conn,
        )
    df = df.dropna(subset=["type", "content"])
    df = df[df["content"].astype(str).str.len() >= 4]
    if sample and len(df) > sample:
        df = df.sample(n=sample, random_state=RANDOM_SEED)
    return df["content"].astype(str).tolist(), df["type"].astype(str).tolist()


def evaluate_predictor(predictor, texts: List[str], labels: List[str]) -> Dict:
    """统一评估一个 Predictor，返回指标字典。"""
    y_true, y_pred = [], []
    latencies = []
    errors = 0

    for text, label in zip(texts, labels):
        t0 = time.perf_counter()
        try:
            result = predictor.predict(text)
            elapsed = (time.perf_counter() - t0) * 1000.0
            latencies.append(elapsed)
            y_true.append(label)
            y_pred.append(result.get("disease", "无法判断"))
        except Exception:
            errors += 1

    if not y_true:
        raise RuntimeError(f"模型 {predictor.name} 无有效预测结果（errors={errors}）")

    classes = sorted(set(y_true) | set(y_pred))
    report = classification_report(
        y_true, y_pred, target_names=None, labels=classes,
        output_dict=True, zero_division=0,
    )
    per_class = {
        c: {
            "precision": round(report[c]["precision"], 4),
            "recall": round(report[c]["recall"], 4),
            "f1": round(report[c]["f1-score"], 4),
            "support": int(report[c]["support"]),
        }
        for c in classes
        if c in report
    }
    cm = confusion_matrix(y_true, y_pred, labels=classes)

    return {
        "model": predictor.name,
        "n_samples": len(y_true),
        "errors": errors,
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "macro_f1": round(float(f1_score(y_true, y_pred, average="macro", zero_division=0)), 4),
        "precision": round(
            float(precision_score(y_true, y_pred, average="macro", zero_division=0)), 4
        ),
        "recall": round(
            float(recall_score(y_true, y_pred, average="macro", zero_division=0)), 4
        ),
        "avg_latency_ms": round(float(np.mean(latencies)), 2),
        "p95_latency_ms": round(float(np.percentile(latencies, 95)), 2),
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
        "confusion_labels": classes,
    }


def register_metrics(
    model_name: str,
    version: str,
    path: str,
    metrics: Dict,
    trained_at: Optional[str] = None,
) -> int:
    """把评估结果写入 model_versions / model_metrics（对齐任务(3) insert_evaluation）。"""
    from backend.repositories.model_repository import model_repository

    trained = None
    if trained_at:
        try:
            trained = datetime.strptime(trained_at, "%Y-%m-%d %H:%M:%S")
        except Exception:
            trained = None
    if trained is None:
        trained = datetime.now()

    try:
        model_repository.ensure_tables()
    except Exception:
        pass

    scalar_keys = (
        "accuracy", "macro_f1", "precision", "recall",
        "n_samples", "errors", "avg_latency_ms", "p95_latency_ms",
        "cv_accuracy_mean", "cv_macro_f1_mean",
        "cv_accuracy_std", "cv_macro_f1_std",
    )
    metric_rows = []
    for key in scalar_keys:
        if key in metrics and metrics[key] is not None:
            try:
                metric_rows.append((key, round(float(metrics[key]), 4), None))
            except (TypeError, ValueError):
                pass
    for key in ("per_class", "confusion_matrix", "confusion_labels", "classes", "history"):
        if key in metrics and metrics[key] is not None:
            detail = metrics[key]
            if key == "confusion_matrix" and isinstance(detail, list):
                detail = {
                    "classes": metrics.get("confusion_labels") or metrics.get("classes") or [],
                    "matrix": detail,
                }
            metric_rows.append((key, None, detail))

    # version 列 VARCHAR(32)：基础版本号截断 + 短时间戳
    short_ver = "%s-e%s" % (str(version)[:19], datetime.now().strftime("%m%d%H%M%S"))
    return model_repository.insert_evaluation(
        model_name=model_name,
        version=short_ver,
        path=path,
        accuracy=_safe_float(metrics.get("accuracy") or metrics.get("cv_accuracy_mean")),
        macro_f1=_safe_float(metrics.get("macro_f1") or metrics.get("cv_macro_f1_mean")),
        trained_at=trained,
        metrics=metric_rows,
        is_online=False,
    )


def _safe_float(value):
    if value is None:
        return None
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _default_version_for(model_name: str) -> str:
    if model_name == "textcnn":
        from machine.textcnn import resolve_latest_version

        ver = resolve_latest_version()
        return ver or time.strftime("v%Y%m%d-%H%M%S")
    if model_name == "bert":
        return os.getenv("BERT_MODEL_VERSION", "bert-v1")
    if model_name == "baseline":
        try:
            from spiders.model_trainer import model_trainer

            return model_trainer.model_status.get("model_version", "baseline-v1")
        except Exception:
            return "baseline-v1"
    return f"{model_name}-v1"


def _default_path_for(model_name: str) -> str:
    if model_name == "textcnn":
        from machine.textcnn import REGISTRY_ROOT, resolve_latest_version

        ver = resolve_latest_version()
        return os.path.join(REGISTRY_ROOT, ver or "", "model.pt")
    if model_name == "bert":
        return os.path.join("machine", "medical_model.pth")
    if model_name == "baseline":
        return os.path.join("spiders", "models", "classifier_model.pkl")
    return model_name


def run(models: List[str], sample: int = DEFAULT_SAMPLE) -> Dict:
    from backend.ml.registry import model_registry

    texts, labels = load_test_data(sample)
    print(f"测试样本: {len(texts)} 条，类别数: {len(set(labels))}")

    results = {}
    for name in models:
        print(f"\n=== 评估模型: {name} ===")
        try:
            predictor = model_registry.get(name)
            metrics = evaluate_predictor(predictor, texts, labels)
            version_id = register_metrics(
                model_name=name,
                version=_default_version_for(name),
                path=_default_path_for(name),
                metrics=metrics,
            )
            metrics["versionId"] = version_id
            results[name] = {"status": "ok", "metrics": metrics}
            print(
                f"✅ {name}: acc={metrics['accuracy']} macro_f1={metrics['macro_f1']} "
                f"latency={metrics['avg_latency_ms']}ms -> version_id={version_id}"
            )
        except Exception as exc:
            results[name] = {"status": "failed", "error": str(exc)}
            print(f"❌ {name} 评估失败: {exc}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="模型评估并写入 model_versions/model_metrics")
    parser.add_argument("--models", type=str, default="bert,textcnn,baseline")
    parser.add_argument("--sample", type=int, default=DEFAULT_SAMPLE)
    args = parser.parse_args()

    model_names = [m.strip() for m in args.models.split(",") if m.strip()]
    outcome = run(model_names, sample=args.sample)
    print("\n" + json.dumps(outcome, ensure_ascii=False, indent=2, default=str))
