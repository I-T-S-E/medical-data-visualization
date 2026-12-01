"""病例数据的只读分析查询（工具层数据访问）。

安全约束（与 SRS / 任务 6.3 对齐）：
- 只允许 SELECT；
- 表名只允许 ``cases``（白名单）；
- 所有外部值使用参数化占位符，禁止模型生成裸 SQL；
- 单次查询 LIMIT <= 200；
- 会话级 ``MAX_EXECUTION_TIME=5000`` + 连接 read_timeout=5s。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pymysql

from utils.db_config import get_db_config

MAX_LIMIT = 200
QUERY_TIMEOUT_MS = 5000
ALLOWED_TABLES = {"cases"}

_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|replace\s+into|grant|revoke|call|"
    r"load_file|outfile|dumpfile|for\s+update|lock\s+in\s+share\s+mode)\b",
    re.IGNORECASE,
)
_TABLE_REF = re.compile(r"\b(?:from|join)\s+`?([A-Za-z0-9_]+)`?", re.IGNORECASE)


class UnsafeQueryError(ValueError):
    """SQL 未通过只读白名单校验。"""


def assert_read_only(sql: str) -> None:
    """校验 SQL 只读、单语句、仅访问白名单表。"""
    if not sql or not sql.strip():
        raise UnsafeQueryError("SQL 不能为空")
    stripped = sql.strip()
    if ";" in stripped:
        raise UnsafeQueryError("不允许多语句")
    if "--" in stripped or "/*" in stripped or "#" in stripped:
        raise UnsafeQueryError("不允许 SQL 注释")
    if not stripped.upper().startswith("SELECT"):
        raise UnsafeQueryError("只允许 SELECT 查询")
    if _FORBIDDEN_SQL.search(stripped):
        raise UnsafeQueryError("SQL 包含写操作或危险函数")
    tables = {t.lower() for t in _TABLE_REF.findall(stripped)}
    if not tables or not tables.issubset(ALLOWED_TABLES):
        raise UnsafeQueryError("SQL 访问了非白名单表: {t}".format(t=sorted(tables)))


def _limit(value: Any, default: int = 50) -> int:
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, MAX_LIMIT))


def _clean_text(value: Any, max_len: int = 80) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    text = re.sub(r"\s+", " ", text)
    return text[:max_len]


def _clean_disease(value: Any) -> str:
    text = _clean_text(value)
    for suffix in ("患者", "病例", "病人", "的病例", "人群"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


def _parse_date(value: Any) -> Optional[date]:
    text = _clean_text(value, 20)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m-%d", "%m.%d"):
        try:
            dt = datetime.strptime(text, fmt)
            if fmt in ("%m-%d", "%m.%d"):
                return date(2000, dt.month, dt.day)
            return dt.date()
        except ValueError:
            continue
    return None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# 兼容 cases.time 的两种历史格式：01.09 / 2026-01-09
DATE_EXPR = (
    "CASE "
    "WHEN `time` REGEXP '^[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}' "
    "THEN STR_TO_DATE(LEFT(REPLACE(`time`, '/', '-'), 10), '%Y-%m-%d') "
    "WHEN `time` REGEXP '^[0-9]{1,2}\\.[0-9]{1,2}' "
    "THEN STR_TO_DATE(CONCAT('2000-', REPLACE(SUBSTRING_INDEX(`time`, ' ', 1), '.', '-')), '%Y-%m-%d') "
    "END"
)

# pymysql 在带参数执行时会用 Python 的 % 格式化，因此带参数的 SQL 中
# MySQL 日期格式里的 % 需要写成 %%。latest_case_date 无参数，使用未转义版本。
DATE_EXPR_SQL = DATE_EXPR.replace("%", "%%")

DIMENSION_EXPRESSIONS = {
    "disease": "COALESCE(NULLIF(`type`, ''), '未知')",
    "gender": "COALESCE(NULLIF(`gender`, ''), '未知')",
    "hospital": "COALESCE(NULLIF(`docHospital`, ''), '未知')",
    "department": "COALESCE(NULLIF(`department`, ''), '未知')",
    "age": "CAST(NULLIF(`age`, '') AS UNSIGNED)",
    "age_group": (
        "CASE "
        "WHEN `age` IS NULL OR `age` = '' OR `age` NOT REGEXP '^[0-9]+$' THEN '未知' "
        "WHEN CAST(`age` AS UNSIGNED) < 18 THEN '18岁以下' "
        "WHEN CAST(`age` AS UNSIGNED) < 30 THEN '18-29岁' "
        "WHEN CAST(`age` AS UNSIGNED) < 40 THEN '30-39岁' "
        "WHEN CAST(`age` AS UNSIGNED) < 50 THEN '40-49岁' "
        "WHEN CAST(`age` AS UNSIGNED) < 60 THEN '50-59岁' "
        "WHEN CAST(`age` AS UNSIGNED) < 70 THEN '60-69岁' "
        "ELSE '70岁及以上' END"
    ),
    "month": "DATE_FORMAT({d}, '%%Y-%%m')".format(d=DATE_EXPR_SQL),
}

AGE_GROUP_ORDER = ["18岁以下", "18-29岁", "30-39岁", "40-49岁", "50-59岁", "60-69岁", "70岁及以上", "未知"]


class AnalyticsRepository:
    def __init__(self):
        self._latest_date_cache: Optional[date] = None
        self._latest_date_loaded = False

    @staticmethod
    def _connect():
        return pymysql.connect(
            **get_db_config(),
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
            read_timeout=5,
            write_timeout=5,
        )

    def _cursor(self, conn):
        cur = conn.cursor()
        try:
            cur.execute("SET SESSION MAX_EXECUTION_TIME = {ms}".format(ms=QUERY_TIMEOUT_MS))
        except Exception:
            # MySQL 5.7 不支持该变量，连接级 read_timeout 仍然生效
            pass
        return cur

    def latest_case_date(self, cur=None) -> Optional[date]:
        if self._latest_date_loaded:
            return self._latest_date_cache
        own_conn = None
        try:
            if cur is None:
                own_conn = self._connect()
                cur = self._cursor(own_conn)
            sql = "SELECT MAX({expr}) AS latest FROM cases".format(expr=DATE_EXPR)
            assert_read_only(sql)
            cur.execute(sql)
            row = cur.fetchone() or {}
            value = row.get("latest")
            if isinstance(value, datetime):
                value = value.date()
            self._latest_date_cache = value if isinstance(value, date) else None
            self._latest_date_loaded = True
            return self._latest_date_cache
        except Exception:
            return None
        finally:
            if own_conn is not None:
                own_conn.close()

    def _filters(
        self,
        raw: Optional[Dict[str, Any]],
        cur=None,
    ) -> Tuple[str, List[Any], Dict[str, Any]]:
        """把工具参数转成参数化 WHERE 条件与可回显的 filters。"""
        raw = raw if isinstance(raw, dict) else {}
        clauses: List[str] = []
        params: List[Any] = []
        applied: Dict[str, Any] = {}

        disease = _clean_disease(raw.get("disease"))
        if disease:
            clauses.append("`type` = %s")
            params.append(disease)
            applied["disease"] = disease

        gender = _clean_text(raw.get("gender"), 8)
        if gender in ("男", "女"):
            clauses.append("`gender` = %s")
            params.append(gender)
            applied["gender"] = gender

        hospital = _clean_text(raw.get("hospital"))
        if hospital:
            clauses.append("`docHospital` = %s")
            params.append(hospital)
            applied["hospital"] = hospital

        department = _clean_text(raw.get("department"))
        if department:
            clauses.append("`department` = %s")
            params.append(department)
            applied["department"] = department

        age_min = raw.get("ageMin")
        age_max = raw.get("ageMax")
        try:
            if age_min is not None and str(age_min).strip() != "":
                age_min = max(0, min(int(age_min), 120))
                clauses.append("CAST(`age` AS UNSIGNED) >= %s AND `age` REGEXP '^[0-9]+$'")
                params.append(age_min)
                applied["ageMin"] = age_min
            if age_max is not None and str(age_max).strip() != "":
                age_max = max(0, min(int(age_max), 120))
                clauses.append("CAST(`age` AS UNSIGNED) <= %s AND `age` REGEXP '^[0-9]+$'")
                params.append(age_max)
                applied["ageMax"] = age_max
        except (TypeError, ValueError):
            pass

        start = _parse_date(raw.get("startDate"))
        end = _parse_date(raw.get("endDate"))
        range_days = raw.get("rangeDays")
        try:
            range_days = int(range_days) if range_days not in (None, "") else None
        except (TypeError, ValueError):
            range_days = None

        if range_days and start is None and end is None:
            latest = self.latest_case_date(cur)
            if latest:
                start = latest - timedelta(days=max(1, min(range_days, 3650)) - 1)
                end = latest
        if start:
            clauses.append("{d} >= %s".format(d=DATE_EXPR_SQL))
            params.append(start)
            applied["startDate"] = start.isoformat()
        if end:
            clauses.append("{d} <= %s".format(d=DATE_EXPR_SQL))
            params.append(end)
            applied["endDate"] = end.isoformat()

        return (" WHERE " + " AND ".join("({c})".format(c=c) for c in clauses)) if clauses else "", params, applied

    def _rows(self, cur, sql: str, params: Tuple[Any, ...]) -> List[Dict[str, Any]]:
        assert_read_only(sql)
        cur.execute(sql, params)
        return list(cur.fetchall() or [])

    def _total(self, cur, where: str, params: List[Any]) -> int:
        sql = "SELECT COUNT(*) AS total FROM cases" + where
        assert_read_only(sql)
        cur.execute(sql, tuple(params))
        row = cur.fetchone() or {}
        return int(row.get("total") or 0)

    # ------------------------------------------------------------------ #
    # 工具查询
    # ------------------------------------------------------------------ #
    def query_cases_stats(
        self,
        dimension: str,
        filters: Optional[Dict[str, Any]] = None,
        limit: int = 20,
    ) -> Dict[str, Any]:
        if dimension not in DIMENSION_EXPRESSIONS:
            raise ValueError("不支持的统计维度: {d}".format(d=dimension))

        limit = _limit(limit, 20)
        conn = self._connect()
        try:
            cur = self._cursor(conn)
            where, params, applied = self._filters(filters, cur)
            total = self._total(cur, where, params)
            expr = DIMENSION_EXPRESSIONS[dimension]
            order = "value DESC"
            if dimension == "month":
                order = "name ASC"
            elif dimension == "age":
                order = "CAST(name AS UNSIGNED) ASC"
            sql = (
                "SELECT {expr} AS name, COUNT(*) AS value FROM cases{w} "
                "GROUP BY name ORDER BY {order} LIMIT %s".format(
                    expr=expr, w=where, order=order
                )
            )
            raw_rows = self._rows(cur, sql, tuple(params + [limit]))
        finally:
            conn.close()

        rows = [
            {"name": str(r.get("name") if r.get("name") is not None else "未知"), "value": int(r.get("value") or 0)}
            for r in raw_rows
        ]
        if dimension == "age_group":
            rows.sort(key=lambda r: AGE_GROUP_ORDER.index(r["name"]) if r["name"] in AGE_GROUP_ORDER else 99)
        if dimension == "month":
            rows = [{"name": _month_label(r["name"]), "value": r["value"], "key": r["name"]} for r in rows]
        return {
            "dimension": dimension,
            "rows": rows,
            "total": total,
            "filters": applied,
            "limit": limit,
        }

    def top_hospitals(
        self,
        disease: Optional[str] = None,
        limit: int = 10,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        merged = dict(filters or {})
        if disease:
            merged["disease"] = disease
        result = self.query_cases_stats("hospital", merged, limit=limit)
        return {
            "rows": result["rows"],
            "total": result["total"],
            "filters": result["filters"],
            "limit": result["limit"],
        }

    def trend_by_month(self, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        result = self.query_cases_stats("month", filters, limit=MAX_LIMIT)
        rows = sorted(result["rows"], key=lambda r: r.get("key") or "")
        return {
            "rows": [{"name": r["name"], "value": r["value"], "month": r.get("key")} for r in rows],
            "total": result["total"],
            "filters": result["filters"],
        }

    def find_similar_cases(
        self,
        text: str,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        top_k = _limit(top_k, 5)
        keywords = _extract_keywords(text)
        conn = self._connect()
        try:
            cur = self._cursor(conn)
            where, params, applied = self._filters(filters, cur)
            if keywords:
                likes = []
                for kw in keywords:
                    likes.append("(`content` LIKE %s ESCAPE '\\\\' OR `type` LIKE %s ESCAPE '\\\\')")
                    like = "%{kw}%".format(kw=_escape_like(kw))
                    params.extend([like, like])
                extra = " AND " + " OR ".join(likes) if likes else ""
                if where:
                    where = where + extra
                else:
                    where = " WHERE " + " OR ".join(likes)
            sql = (
                "SELECT `id`, `type`, `gender`, `age`, `time`, `docHospital`, `department`, `content` "
                "FROM cases{w} LIMIT {n}".format(w=where, n=MAX_LIMIT)
            )
            raw = self._rows(cur, sql, tuple(params))
        finally:
            conn.close()

        scored = []
        for row in raw:
            content = str(row.get("content") or "")
            disease = str(row.get("type") or "")
            score = 0
            for kw in keywords:
                score += content.count(kw) * 2 + disease.count(kw) * 3
            if score <= 0 and keywords:
                continue
            scored.append(
                {
                    "id": row.get("id"),
                    "disease": disease,
                    "gender": row.get("gender"),
                    "age": row.get("age"),
                    "time": row.get("time"),
                    "hospital": row.get("docHospital"),
                    "department": row.get("department"),
                    "snippet": content[:160],
                    "score": score,
                }
            )
        scored.sort(key=lambda r: r.get("score") or 0, reverse=True)
        return {
            "rows": scored[:top_k],
            "keywords": keywords,
            "filters": applied,
            "total": len(scored),
        }


def _month_label(key: str) -> str:
    try:
        year, month = str(key).split("-")
        if year == "2000":
            return "{m}月".format(m=int(month))
        return "{y}-{m}".format(y=year, m=month)
    except Exception:
        return str(key)


def _extract_keywords(text: str) -> List[str]:
    text = _clean_text(text, 500)
    if not text:
        return []
    stopwords = {
        "患者", "病例", "病人", "请问", "哪些", "什么", "怎么", "如何", "可以", "一个", "最近",
        "一个月", "医院", "医生", "情况", "数据", "分析", "统计", "分布", "最多", "相关",
    }
    try:
        import jieba  # type: ignore

        words = [w.strip() for w in jieba.cut(text) if len(w.strip()) >= 2]
    except Exception:
        words = []
        for chunk in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}", text):
            if len(chunk) <= 4:
                words.append(chunk)
            else:
                words.extend(chunk[i : i + 2] for i in range(0, len(chunk) - 1, 2))
    result: List[str] = []
    for word in words:
        if word in stopwords or word.isdigit():
            continue
        if word not in result:
            result.append(word)
    return result[:8]
