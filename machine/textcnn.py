"""
TextCNN 疾病文本分类（任务(6) 新增神经网络模型）。

结构：Embedding -> 多尺度卷积核(2/3/4/5) -> GlobalMaxPool -> Dropout -> FC
分词：字符级（无需外部词表，推理与训练口径一致）

训练：
    python machine/textcnn.py                # 从 MySQL 拉取数据训练
    python machine/textcnn.py --epochs 15    # 指定轮数

产物：
    machine/registry/textcnn/<version>/model.pt   # 权重 + 词表 + 类别 + 配置
    machine/registry/textcnn/<version>/metrics.json
    machine/registry/textcnn/latest -> <version>  # 文本文件记录当前版本
"""

import argparse
import json
import os
import random
import re
import sys
import time
from typing import Dict, List, Optional, Tuple

# 保证直接运行 python machine/textcnn.py 时能找到项目根下的 utils/backend
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# Windows GBK 控制台下避免 emoji 打印崩溃
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)
from sklearn.model_selection import StratifiedKFold, train_test_split
from torch.utils.data import DataLoader, Dataset

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REGISTRY_ROOT = os.path.join(BASE_DIR, "registry", "textcnn")
PAD_TOKEN = "<pad>"
UNK_TOKEN = "<unk>"

# ============ 超参数（与扩展方案 7.1 保持一致） ============
MAX_LEN = 256
EMBED_DIM = 128
KERNEL_SIZES = (2, 3, 4, 5)
NUM_FILTERS = 100
DROPOUT = 0.5
LR = 2e-3
BATCH_SIZE = 32
EPOCHS = 12
PATIENCE = 3  # EarlyStopping
MAX_VOCAB = 20000
RANDOM_SEED = 42

DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


# ======================================================================
# 文本与词表
# ======================================================================
def tokenize(text: str) -> List[str]:
    """字符级分词：仅保留非空白字符（与训练口径必须一致）。"""
    return [ch for ch in str(text) if not ch.isspace()]


def build_vocab(texts, max_vocab: int = MAX_VOCAB) -> Dict[str, int]:
    """按频率构建字符词表。"""
    freq: Dict[str, int] = {}
    for t in texts:
        for ch in tokenize(t):
            freq[ch] = freq.get(ch, 0) + 1
    vocab = {PAD_TOKEN: 0, UNK_TOKEN: 1}
    for ch, _ in sorted(freq.items(), key=lambda x: (-x[1], x[0])):
        if len(vocab) >= max_vocab:
            break
        if ch not in vocab:
            vocab[ch] = len(vocab)
    return vocab


def encode_text(text: str, vocab: Dict[str, int], max_len: int = MAX_LEN) -> List[int]:
    ids = [vocab.get(ch, vocab[UNK_TOKEN]) for ch in tokenize(text)][:max_len]
    ids += [vocab[PAD_TOKEN]] * (max_len - len(ids))
    return ids


# ======================================================================
# 数据集
# ======================================================================
class TextCNNDataset(Dataset):
    def __init__(self, texts, labels, vocab, max_len=MAX_LEN):
        self.encodings = [encode_text(t, vocab, max_len) for t in texts]
        self.labels = list(labels)

    def __len__(self):
        return len(self.labels)

    def __getitem__(self, idx):
        return (
            torch.tensor(self.encodings[idx], dtype=torch.long),
            torch.tensor(self.labels[idx], dtype=torch.long),
        )


# ======================================================================
# 网络结构
# ======================================================================
class TextCNN(nn.Module):
    """Kim (2014) TextCNN：多尺度卷积 + 全局最大池化。"""

    def __init__(
        self,
        vocab_size: int,
        num_classes: int,
        embed_dim: int = EMBED_DIM,
        kernel_sizes=KERNEL_SIZES,
        num_filters: int = NUM_FILTERS,
        dropout: float = DROPOUT,
        pad_idx: int = 0,
    ):
        super().__init__()
        self.embedding = nn.Embedding(vocab_size, embed_dim, padding_idx=pad_idx)
        self.convs = nn.ModuleList(
            [
                nn.Conv1d(in_channels=embed_dim, out_channels=num_filters, kernel_size=k)
                for k in kernel_sizes
            ]
        )
        self.dropout = nn.Dropout(dropout)
        self.fc = nn.Linear(num_filters * len(kernel_sizes), num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (B, L)
        emb = self.embedding(x)              # (B, L, E)
        emb = emb.transpose(1, 2)            # (B, E, L)
        conv_outs = [
            torch.relu(conv(emb)).max(dim=2).values for conv in self.convs
        ]                                    # 每个 (B, F)
        cat = torch.cat(conv_outs, dim=1)    # (B, F * K)
        return self.fc(self.dropout(cat))


# ======================================================================
# 训练 / 推理 / 评估
# ======================================================================
def _set_seed(seed: int = RANDOM_SEED):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def _train_one_fold(
    model: nn.Module,
    train_loader: DataLoader,
    val_loader: DataLoader,
    epochs: int,
    patience: int,
    lr: float,
    class_weights: Optional[torch.Tensor] = None,
) -> Tuple[nn.Module, Dict, List[float]]:
    """训练单折，按 val macro-F1 做 EarlyStopping，返回最佳模型与历史。"""
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr)
    loss_fn = nn.CrossEntropyLoss(weight=class_weights).to(DEVICE)
    best_f1, best_state, bad_epochs = -1.0, None, 0
    history = {"train_loss": [], "val_f1": []}

    for epoch in range(epochs):
        model.train()
        total_loss, steps = 0.0, 0
        for xb, yb in train_loader:
            xb, yb = xb.to(DEVICE), yb.to(DEVICE)
            optimizer.zero_grad()
            logits = model(xb)
            loss = loss_fn(logits, yb)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()
            total_loss += loss.item()
            steps += 1

        avg_loss = total_loss / max(steps, 1)
        val_f1, _ = _eval_loader(model, val_loader)
        history["train_loss"].append(round(avg_loss, 4))
        history["val_f1"].append(round(val_f1, 4))
        print(f"  epoch {epoch + 1}/{epochs}  loss={avg_loss:.4f}  val_macro_f1={val_f1:.4f}")

        if val_f1 > best_f1 + 1e-4:
            best_f1 = val_f1
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            bad_epochs = 0
        else:
            bad_epochs += 1
            if bad_epochs >= patience:
                print(f"  EarlyStopping at epoch {epoch + 1}")
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    return model, history, history["val_f1"]


@torch.no_grad()
def _eval_loader(model: nn.Module, loader: DataLoader) -> Tuple[float, List[int]]:
    model.eval()
    ys, preds = [], []
    for xb, yb in loader:
        xb = xb.to(DEVICE)
        logits = model(xb)
        preds.extend(logits.argmax(dim=1).cpu().numpy().tolist())
        ys.extend(yb.numpy().tolist())
    f1 = f1_score(ys, preds, average="macro", zero_division=0) if ys else 0.0
    return float(f1), preds


def _class_weights(labels: List[int], num_classes: int) -> torch.Tensor:
    """类别不平衡：按频率倒数加权。"""
    counts = np.bincount(labels, minlength=num_classes).astype(np.float64)
    counts[counts == 0] = 1.0
    w = counts.sum() / (num_classes * counts)
    return torch.tensor(w, dtype=torch.float32).to(DEVICE)


def _save_version(
    model: nn.Module,
    vocab: Dict[str, int],
    classes: List[str],
    metrics: Dict,
    version: Optional[str] = None,
) -> str:
    version = version or time.strftime("v%Y%m%d-%H%M%S")
    out_dir = os.path.join(REGISTRY_ROOT, version)
    os.makedirs(out_dir, exist_ok=True)

    payload = {
        "model_state": model.state_dict(),
        "vocab": vocab,
        "classes": classes,
        "config": {
            "max_len": MAX_LEN,
            "embed_dim": EMBED_DIM,
            "kernel_sizes": list(KERNEL_SIZES),
            "num_filters": NUM_FILTERS,
            "dropout": DROPOUT,
        },
    }
    torch.save(payload, os.path.join(out_dir, "model.pt"))
    with open(os.path.join(out_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)

    # 更新 latest 指针
    os.makedirs(REGISTRY_ROOT, exist_ok=True)
    with open(os.path.join(REGISTRY_ROOT, "latest"), "w", encoding="utf-8") as f:
        f.write(version)
    return version


def resolve_latest_version() -> Optional[str]:
    pointer = os.path.join(REGISTRY_ROOT, "latest")
    if os.path.exists(pointer):
        with open(pointer, encoding="utf-8") as f:
            ver = f.read().strip()
        if ver and os.path.isdir(os.path.join(REGISTRY_ROOT, ver)):
            return ver
    if os.path.isdir(REGISTRY_ROOT):
        candidates = sorted(
            d for d in os.listdir(REGISTRY_ROOT) if os.path.isdir(os.path.join(REGISTRY_ROOT, d))
        )
        if candidates:
            return candidates[-1]
    return None


def load_bundle(version: Optional[str] = None) -> Tuple[nn.Module, Dict, List[str], Dict]:
    """加载模型包，返回 (model, vocab, classes, config)。"""
    version = version or resolve_latest_version()
    if not version:
        raise FileNotFoundError(
            f"未找到 TextCNN 模型，请先运行: python machine/textcnn.py（目录 {REGISTRY_ROOT}）"
        )
    path = os.path.join(REGISTRY_ROOT, version, "model.pt")
    if not os.path.exists(path):
        raise FileNotFoundError(f"TextCNN 模型文件不存在: {path}")

    bundle = torch.load(path, map_location=DEVICE)
    cfg = bundle.get("config", {})
    model = TextCNN(
        vocab_size=len(bundle["vocab"]),
        num_classes=len(bundle["classes"]),
        embed_dim=cfg.get("embed_dim", EMBED_DIM),
        kernel_sizes=tuple(cfg.get("kernel_sizes", KERNEL_SIZES)),
        num_filters=cfg.get("num_filters", NUM_FILTERS),
        dropout=cfg.get("dropout", DROPOUT),
    )
    model.load_state_dict(bundle["model_state"])
    model.to(DEVICE)
    model.eval()
    return model, bundle["vocab"], list(bundle["classes"]), cfg


@torch.no_grad()
def predict_probs(model: nn.Module, vocab: Dict, text: str) -> np.ndarray:
    model.eval()
    ids = torch.tensor([encode_text(text, vocab)], dtype=torch.long).to(DEVICE)
    logits = model(ids)
    return torch.softmax(logits, dim=1).cpu().numpy()[0]


# ======================================================================
# 训练入口
# ======================================================================
def load_training_data() -> pd.DataFrame:
    """从 MySQL 读取训练数据。"""
    from sqlalchemy import create_engine, text

    from utils.db_config import get_sqlalchemy_url

    engine = create_engine(get_sqlalchemy_url())
    with engine.connect() as conn:
        df = pd.read_sql(
            text("SELECT type, content FROM cases "
                 "WHERE content IS NOT NULL AND content != '' AND type IS NOT NULL AND type != '类型'"),
            conn,
        )
    df["content"] = df["content"].fillna("").astype(str)
    df["type"] = df["type"].fillna("未知").astype(str)
    return df


def train(
    df: Optional[pd.DataFrame] = None,
    epochs: int = EPOCHS,
    k_folds: int = 0,
    version: Optional[str] = None,
) -> Dict:
    """训练 TextCNN。

    k_folds > 0 时执行 k 折交叉验证（最后一折模型用于保存），
    k_folds = 0 时使用 9:1 单次切分（与 BERT 训练口径一致）。
    """
    _set_seed()
    if df is None:
        df = load_training_data()
    if df.empty:
        raise RuntimeError("训练数据为空，请检查 cases 表")

    classes = sorted(df["type"].unique().tolist())
    class_to_idx = {c: i for i, c in enumerate(classes)}
    labels = df["type"].map(class_to_idx).tolist()
    texts = df["content"].tolist()
    vocab = build_vocab(texts)
    print(f"样本数={len(texts)}  类别数={len(classes)}  词表={len(vocab)}  device={DEVICE}")
    print(f"类别: {classes}")

    # 类别权重（不平衡）
    weights = _class_weights(labels, len(classes))

    metrics: Dict = {"classes": classes, "n_samples": len(texts)}

    if k_folds and k_folds > 1:
        print(f"=== {k_folds} 折交叉验证 ===")
        skf = StratifiedKFold(n_splits=k_folds, shuffle=True, random_state=RANDOM_SEED)
        fold_f1s, fold_accs = [], []
        reports = []
        y_true_all, y_pred_all = [], []
        model = None
        for fold, (tr_idx, va_idx) in enumerate(skf.split(texts, labels), 1):
            print(f"-- Fold {fold}/{k_folds} --")
            tr_texts = [texts[i] for i in tr_idx]
            tr_labels = [labels[i] for i in tr_idx]
            va_texts = [texts[i] for i in va_idx]
            va_labels = [labels[i] for i in va_idx]

            model = TextCNN(vocab_size=len(vocab), num_classes=len(classes)).to(DEVICE)
            train_loader = DataLoader(
                TextCNNDataset(tr_texts, tr_labels, vocab), batch_size=BATCH_SIZE, shuffle=True
            )
            val_loader = DataLoader(
                TextCNNDataset(va_texts, va_labels, vocab), batch_size=BATCH_SIZE
            )
            model, _, _ = _train_one_fold(
                model, train_loader, val_loader, epochs, PATIENCE, LR, weights
            )
            _, preds = _eval_loader(model, val_loader)
            fold_f1s.append(f1_score(va_labels, preds, average="macro", zero_division=0))
            fold_accs.append(accuracy_score(va_labels, preds))
            y_true_all.extend(va_labels)
            y_pred_all.extend(preds)
            reports.append(
                classification_report(
                    va_labels, preds, target_names=classes, output_dict=True, zero_division=0
                )
            )
            print(f"  fold{fold}: macro_f1={fold_f1s[-1]:.4f} acc={fold_accs[-1]:.4f}")

        metrics.update(
            {
                "cv_folds": k_folds,
                "cv_macro_f1_mean": round(float(np.mean(fold_f1s)), 4),
                "cv_macro_f1_std": round(float(np.std(fold_f1s)), 4),
                "cv_accuracy_mean": round(float(np.mean(fold_accs)), 4),
                "cv_accuracy_std": round(float(np.std(fold_accs)), 4),
                "per_class": {
                    classes[i]: {
                        "precision": round(reports[-1][classes[i]]["precision"], 4),
                        "recall": round(reports[-1][classes[i]]["recall"], 4),
                        "f1": round(reports[-1][classes[i]]["f1-score"], 4),
                        "support": int(reports[-1][classes[i]]["support"]),
                    }
                    for i in range(len(classes))
                },
                "confusion_matrix": confusion_matrix(
                    y_true_all, y_pred_all, labels=list(range(len(classes)))
                ).tolist(),
                "macro_f1": round(float(np.mean(fold_f1s)), 4),
                "accuracy": round(float(np.mean(fold_accs)), 4),
            }
        )
        # 用全部数据再训一版最终模型用于部署
        print("=== 用全量数据训练部署模型 ===")
        model = TextCNN(vocab_size=len(vocab), num_classes=len(classes)).to(DEVICE)
        all_loader = DataLoader(
            TextCNNDataset(texts, labels, vocab), batch_size=BATCH_SIZE, shuffle=True
        )
        # 无验证集：直接训 epochs 轮（保持接口一致，用自身当 val 只取最后一轮状态）
        optimizer = torch.optim.AdamW(model.parameters(), lr=LR)
        loss_fn = nn.CrossEntropyLoss(weight=weights)
        model.train()
        for epoch in range(epochs):
            total, steps = 0.0, 0
            for xb, yb in all_loader:
                xb, yb = xb.to(DEVICE), yb.to(DEVICE)
                optimizer.zero_grad()
                loss = loss_fn(model(xb), yb)
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
                optimizer.step()
                total += loss.item()
                steps += 1
            if (epoch + 1) % 3 == 0:
                print(f"  final epoch {epoch + 1}/{epochs} loss={total / max(steps, 1):.4f}")
    else:
        print("=== 单次 9:1 切分训练 ===")
        idx = list(range(len(texts)))
        tr_idx, va_idx = train_test_split(
            idx, test_size=0.1, random_state=RANDOM_SEED, stratify=labels
        )
        tr_texts, tr_labels = [texts[i] for i in tr_idx], [labels[i] for i in tr_idx]
        va_texts, va_labels = [texts[i] for i in va_idx], [labels[i] for i in va_idx]

        model = TextCNN(vocab_size=len(vocab), num_classes=len(classes)).to(DEVICE)
        train_loader = DataLoader(
            TextCNNDataset(tr_texts, tr_labels, vocab), batch_size=BATCH_SIZE, shuffle=True
        )
        val_loader = DataLoader(TextCNNDataset(va_texts, va_labels, vocab), batch_size=BATCH_SIZE)
        model, history, _ = _train_one_fold(
            model, train_loader, val_loader, epochs, PATIENCE, LR, weights
        )
        _, preds = _eval_loader(model, val_loader)
        macro_f1 = f1_score(va_labels, preds, average="macro", zero_division=0)
        acc = accuracy_score(va_labels, preds)
        report = classification_report(
            va_labels, preds, target_names=classes, output_dict=True, zero_division=0
        )
        metrics.update(
            {
                "macro_f1": round(float(macro_f1), 4),
                "accuracy": round(float(acc), 4),
                "history": history,
                "per_class": {
                    c: {
                        "precision": round(report[c]["precision"], 4),
                        "recall": round(report[c]["recall"], 4),
                        "f1": round(report[c]["f1-score"], 4),
                        "support": int(report[c]["support"]),
                    }
                    for c in classes
                },
                "confusion_matrix": confusion_matrix(
                    va_labels, preds, labels=list(range(len(classes)))
                ).tolist(),
            }
        )
        print(f"val: macro_f1={macro_f1:.4f} acc={acc:.4f}")

    saved_version = _save_version(model, vocab, classes, metrics, version)
    metrics["version"] = saved_version
    metrics["trained_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"✅ TextCNN 已保存: {os.path.join(REGISTRY_ROOT, saved_version)}")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="TextCNN 训练")
    parser.add_argument("--epochs", type=int, default=EPOCHS)
    parser.add_argument("--folds", type=int, default=0, help=">1 启用 k 折交叉验证")
    parser.add_argument("--version", type=str, default=None)
    args = parser.parse_args()
    result = train(epochs=args.epochs, k_folds=args.folds, version=args.version)
    print(json.dumps({k: v for k, v in result.items() if k != "history"},
                     ensure_ascii=False, indent=2))
