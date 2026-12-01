"""相似病例检索（任务(6)）：TF-IDF + 余弦相似度。

BERT 不可用时为 /submitModel 与预测接口提供相似病例推荐，
字段对齐 Pred.vue：{disease, gender, age, visitTime, symptoms, similarity}。
"""

import logging
import threading
from typing import Dict, List, Optional

import numpy as np

logger = logging.getLogger("similar_cases")

MIN_SIMILARITY = 0.05
MAX_ROWS = 8000


class SimilarCaseIndex:
    """病例 TF-IDF 索引（懒加载 + 单例缓存）。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._vectorizer = None
        self._matrix = None
        self._records: List[Dict] = []

    def _ensure(self) -> None:
        if self._matrix is not None:
            return
        with self._lock:
            if self._matrix is not None:
                return
            import pandas as pd
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sqlalchemy import create_engine, text

            from utils.db_config import get_sqlalchemy_url

            engine = create_engine(get_sqlalchemy_url())
            with engine.connect() as conn:
                df = pd.read_sql(
                    text(
                        "SELECT id, `type`, gender, age, time, content FROM cases "
                        "WHERE content IS NOT NULL AND content <> '' "
                        "AND `type` IS NOT NULL AND `type` NOT IN ('类型', '未知') "
                        "ORDER BY id DESC LIMIT :lim"
                    ),
                    conn,
                    params={"lim": MAX_ROWS},
                )
            if df.empty:
                self._records = []
                self._matrix = np.zeros((0, 1))
                self._vectorizer = TfidfVectorizer()
                return

            contents = df["content"].astype(str).tolist()
            vectorizer = TfidfVectorizer(
                analyzer="char",
                ngram_range=(2, 4),
                min_df=2,
                max_features=50000,
            )
            matrix = vectorizer.fit_transform(contents)

            self._records = [
                {
                    "id": int(row.get("id") or 0),
                    "disease": str(row.get("type") or ""),
                    "gender": str(row.get("gender") or "-"),
                    "age": str(row.get("age") or "-"),
                    "visitTime": str(row.get("time") or "-"),
                    "symptoms": (str(row.get("content") or "")[:60] + "..."),
                }
                for row in df.to_dict("records")
            ]
            self._vectorizer = vectorizer
            self._matrix = matrix
            logger.info("相似病例索引构建完成: %s 条", len(self._records))

    def find(self, text: str, top_k: int = 3) -> List[Dict]:
        self._ensure()
        if not self._records or self._matrix is None or self._matrix.shape[0] == 0:
            return []
        query = self._vectorizer.transform([text])
        sims = (self._matrix @ query.T).toarray().ravel()
        top_idx = sims.argsort()[::-1][: max(top_k * 2, top_k)]
        results = []
        for idx in top_idx:
            sim = float(sims[idx])
            if sim < MIN_SIMILARITY:
                continue
            results.append({**self._records[idx], "similarity": round(sim, 4)})
            if len(results) >= top_k:
                break
        return results

    def invalidate(self) -> None:
        with self._lock:
            self._vectorizer = None
            self._matrix = None
            self._records = []


similar_case_index = SimilarCaseIndex()


def find_similar_cases(text: str, top_k: int = 3) -> List[Dict]:
    """查询与描述最相似的历史病例；失败返回空列表。"""
    content = (text or "").strip()
    if len(content) < 4:
        return []
    try:
        return similar_case_index.find(content, top_k=top_k)
    except Exception as exc:
        logger.warning("相似病例检索失败: %s", exc)
        return []
