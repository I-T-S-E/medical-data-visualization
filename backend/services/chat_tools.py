"""数据分析助手的 Function Calling 工具定义、执行与图表生成。

安全边界：
- 模型只能选择工具与传参，无法提交 SQL；
- 参数由 AnalyticsRepository 归一化并参数化执行；
- 单次返回 LIMIT <= 200，查询超时 5s。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from backend.repositories.analytics_repository import AnalyticsRepository

logger = logging.getLogger("chat_tools")

TOOL_LABELS = {
    "query_cases_stats": "病例分组统计",
    "top_hospitals": "医院病例排名",
    "trend_by_month": "月度趋势",
    "find_similar_cases": "相似病例检索",
}

DIMENSION_LABELS = {
    "disease": "疾病类型分布",
    "gender": "性别构成",
    "hospital": "医院分布",
    "department": "科室分布",
    "age": "年龄分布",
    "age_group": "年龄段分布",
    "month": "月度分布",
}

FILTER_SCHEMA = {
    "type": "object",
    "description": "可选筛选条件；日期使用 YYYY-MM-DD，rangeDays 表示相对数据最新日期的最近 N 天。",
    "properties": {
        "disease": {"type": "string", "description": "疾病类型，例如 高血压、肺炎"},
        "gender": {"type": "string", "enum": ["男", "女"], "description": "性别"},
        "hospital": {"type": "string", "description": "医院名称"},
        "department": {"type": "string", "description": "科室名称"},
        "ageMin": {"type": "integer", "minimum": 0, "maximum": 120},
        "ageMax": {"type": "integer", "minimum": 0, "maximum": 120},
        "startDate": {"type": "string", "description": "开始日期 YYYY-MM-DD"},
        "endDate": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
        "rangeDays": {"type": "integer", "minimum": 1, "maximum": 3650},
    },
    "additionalProperties": False,
}

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "query_cases_stats",
            "description": (
                "按维度聚合平台病例数据。适合回答疾病/性别/医院/科室/年龄/月份的分布、"
                "排名、占比与平均特征。只返回聚合结果，不返回裸病例。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "dimension": {
                        "type": "string",
                        "enum": list(DIMENSION_LABELS.keys()),
                        "description": "统计维度",
                    },
                    "filters": FILTER_SCHEMA,
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
                },
                "required": ["dimension"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "top_hospitals",
            "description": "统计病例数最多的医院，可按疾病筛选。适合回答“哪些医院肺炎病例最多”。",
            "parameters": {
                "type": "object",
                "properties": {
                    "disease": {"type": "string", "description": "疾病类型，可选"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                    "filters": FILTER_SCHEMA,
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trend_by_month",
            "description": "按月份统计病例数量趋势，可按疾病、性别、医院等筛选。",
            "parameters": {
                "type": "object",
                "properties": {"filters": FILTER_SCHEMA},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_similar_cases",
            "description": "根据症状描述检索相似的脱敏病例摘要，用于辅助理解典型病例特征。",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "症状或病例描述"},
                    "topK": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                    "filters": FILTER_SCHEMA,
                },
                "required": ["text"],
                "additionalProperties": False,
            },
        },
    },
]


class ChatToolExecutor:
    def __init__(self, repository: Optional[AnalyticsRepository] = None):
        self.repository = repository or AnalyticsRepository()

    # ------------------------------------------------------------------ #
    # 上下文与参数
    # ------------------------------------------------------------------ #
    @staticmethod
    def context_filters(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        context = context if isinstance(context, dict) else {}
        filters: Dict[str, Any] = {}
        if context.get("disease"):
            filters["disease"] = context["disease"]
        if context.get("gender"):
            filters["gender"] = context["gender"]

        date_range = context.get("dateRange") or context.get("range")
        if isinstance(date_range, dict):
            if date_range.get("startDate"):
                filters["startDate"] = date_range["startDate"]
            if date_range.get("endDate"):
                filters["endDate"] = date_range["endDate"]
            if date_range.get("days"):
                filters["rangeDays"] = date_range["days"]
        else:
            mapping = {
                "recent7": 7,
                "recent30": 30,
                "recent90": 90,
                "last30": 30,
                "last7": 7,
            }
            if str(date_range) in mapping:
                filters["rangeDays"] = mapping[str(date_range)]
        return filters

    def _merge_filters(self, context, args: Dict[str, Any]) -> Dict[str, Any]:
        merged = self.context_filters(context)
        supplied = args.get("filters")
        if isinstance(supplied, dict):
            merged.update({k: v for k, v in supplied.items() if v not in (None, "")})
        return merged

    # ------------------------------------------------------------------ #
    # 执行
    # ------------------------------------------------------------------ #
    def execute(self, name: str, args: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = args if isinstance(args, dict) else {}
        try:
            if name == "query_cases_stats":
                dimension = str(args.get("dimension") or "disease")
                result = self.repository.query_cases_stats(
                    dimension=dimension,
                    filters=self._merge_filters(context, args),
                    limit=args.get("limit", 20),
                )
                chart = build_chart(name, result, dimension=dimension)
                summary = summarize(name, result, dimension=dimension)
            elif name == "top_hospitals":
                disease = args.get("disease") or self.context_filters(context).get("disease")
                result = self.repository.top_hospitals(
                    disease=disease,
                    limit=args.get("limit", 10),
                    filters=self._merge_filters(context, args),
                )
                chart = build_chart(name, result)
                summary = summarize(name, result)
            elif name == "trend_by_month":
                result = self.repository.trend_by_month(filters=self._merge_filters(context, args))
                chart = build_chart(name, result)
                summary = summarize(name, result)
            elif name == "find_similar_cases":
                result = self.repository.find_similar_cases(
                    text=str(args.get("text") or ""),
                    top_k=args.get("topK", 5),
                    filters=self._merge_filters(context, args),
                )
                chart = None
                summary = summarize(name, result)
            else:
                raise ValueError("未知工具: {n}".format(n=name))
            return {
                "name": name,
                "args": args,
                "ok": True,
                "result": result,
                "chart": chart,
                "summary": summary,
            }
        except Exception as exc:  # noqa: BLE001
            logger.exception("工具 %s 执行失败", name)
            return {
                "name": name,
                "args": args,
                "ok": False,
                "error": "{t}: {m}".format(t=type(exc).__name__, m=str(exc)[:300]),
                "chart": None,
                "summary": "工具执行失败：{m}".format(m=str(exc)[:200]),
            }


def _title(name: str, result: Dict[str, Any], dimension: Optional[str] = None) -> str:
    filters = result.get("filters") or {}
    prefix = filters.get("disease") or ""
    if name == "query_cases_stats":
        label = DIMENSION_LABELS.get(dimension or result.get("dimension") or "", "病例统计")
    elif name == "top_hospitals":
        label = "医院病例数排名"
    elif name == "trend_by_month":
        label = "月度病例趋势"
    else:
        label = TOOL_LABELS.get(name, name)
    return "{p}{label}".format(p=(prefix + " · ") if prefix else "", label=label)


def _axis_chart(title: str, categories: List[str], values: List[int], chart_type: str = "bar") -> Dict[str, Any]:
    series = {
        "name": "病例数",
        "type": chart_type,
        "data": values,
        "smooth": chart_type == "line",
        "barMaxWidth": 36,
    }
    if chart_type == "line":
        series["itemStyle"] = {"color": "#4fd1ff"}
        series["areaStyle"] = {"opacity": 0.18, "color": "#4fa3ff"}
    else:
        series["itemStyle"] = {
            "color": {
                "type": "linear",
                "x": 0,
                "y": 0,
                "x2": 0,
                "y2": 1,
                "colorStops": [
                    {"offset": 0, "color": "#4fd1ff"},
                    {"offset": 1, "color": "#4fa3ff"},
                ],
            },
            "borderRadius": [4, 4, 0, 0],
        }
    return {
        "title": {"text": title, "left": "center", "textStyle": {"fontSize": 14, "color": "#dcecff"}},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "grid": {"left": "3%", "right": "5%", "bottom": "3%", "top": 48, "containLabel": True},
        "xAxis": {
            "type": "category",
            "data": categories,
            "axisLabel": {"color": "#9fc0e0", "interval": 0, "rotate": 30 if len(categories) > 6 else 0},
            "axisLine": {"lineStyle": {"color": "rgba(79,163,255,0.35)"}},
        },
        "yAxis": {
            "type": "value",
            "axisLabel": {"color": "#9fc0e0"},
            "splitLine": {"lineStyle": {"color": "rgba(79,163,255,0.12)"}},
        },
        "series": [series],
    }


def _pie_chart(title: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "title": {"text": title, "left": "center", "textStyle": {"fontSize": 14, "color": "#dcecff"}},
        "tooltip": {"trigger": "item", "formatter": "{b}: {c} 例 ({d}%)"},
        "legend": {"bottom": 0, "textStyle": {"color": "#9fc0e0"}},
        "series": [
            {
                "name": "病例数",
                "type": "pie",
                "radius": ["38%", "66%"],
                "center": ["50%", "48%"],
                "avoidLabelOverlap": True,
                "itemStyle": {"borderColor": "#071a33", "borderWidth": 2},
                "label": {"color": "#cfe4ff", "formatter": "{b}\n{d}%"},
                "data": [{"name": r["name"], "value": r["value"]} for r in rows],
            }
        ],
        "color": ["#4fd1ff", "#9b8cff", "#f7b84b", "#37e2c4", "#ff7a7a", "#5b8ff9", "#61ddaa"],
    }


def _horizontal_bar_chart(title: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows = list(reversed(rows))
    return {
        "title": {"text": title, "left": "center", "textStyle": {"fontSize": 14, "color": "#dcecff"}},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "grid": {"left": "3%", "right": "6%", "bottom": "3%", "top": 48, "containLabel": True},
        "xAxis": {
            "type": "value",
            "axisLabel": {"color": "#9fc0e0"},
            "splitLine": {"lineStyle": {"color": "rgba(79,163,255,0.12)"}},
        },
        "yAxis": {
            "type": "category",
            "data": [r["name"] for r in rows],
            "axisLabel": {"color": "#9fc0e0"},
            "axisLine": {"lineStyle": {"color": "rgba(79,163,255,0.35)"}},
        },
        "series": [
            {
                "name": "病例数",
                "type": "bar",
                "data": [r["value"] for r in rows],
                "barMaxWidth": 18,
                "itemStyle": {"color": "#4fd1ff", "borderRadius": [0, 4, 4, 0]},
                "label": {"show": True, "position": "right", "color": "#cfe4ff"},
            }
        ],
    }


def build_chart(
    name: str,
    result: Dict[str, Any],
    dimension: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    rows = result.get("rows") or []
    if not rows:
        return None
    title = _title(name, result, dimension=dimension)
    if name == "query_cases_stats":
        dim = dimension or result.get("dimension")
        if dim == "gender" or dim == "department":
            return _pie_chart(title, rows)
        if dim == "hospital":
            return _horizontal_bar_chart(title, rows[:15])
        if dim == "month":
            return _axis_chart(title, [r["name"] for r in rows], [r["value"] for r in rows], "line")
        return _axis_chart(title, [r["name"] for r in rows], [r["value"] for r in rows], "bar")
    if name == "top_hospitals":
        return _horizontal_bar_chart(title, rows)
    if name == "trend_by_month":
        return _axis_chart(title, [r["name"] for r in rows], [r["value"] for r in rows], "line")
    return None


def summarize(name: str, result: Dict[str, Any], dimension: Optional[str] = None) -> str:
    rows = result.get("rows") or []
    total = result.get("total")
    filters = result.get("filters") or {}
    filter_text = "；".join("{k}={v}".format(k=k, v=v) for k, v in filters.items()) or "无"
    if name == "find_similar_cases":
        lines = ["相似病例检索完成，命中 {n} 条；关键词：{k}".format(
            n=len(rows), k="、".join(result.get("keywords") or []) or "无"
        )]
        for idx, row in enumerate(rows[:5], 1):
            lines.append(
                "{i}. [{d}/{g}/{a}岁/{t}] {h}：{s}".format(
                    i=idx,
                    d=row.get("disease") or "未知",
                    g=row.get("gender") or "-",
                    a=row.get("age") or "-",
                    t=row.get("time") or "-",
                    h=row.get("hospital") or "-",
                    s=row.get("snippet") or "",
                )
            )
        return "\n".join(lines)

    label = DIMENSION_LABELS.get(dimension or result.get("dimension") or "", TOOL_LABELS.get(name, name))
    lines = [
        "{label}：共 {total} 条病例，筛选条件：{filters}".format(
            label=label, total=total if total is not None else "未知", filters=filter_text
        )
    ]
    for idx, row in enumerate(rows[:15], 1):
        lines.append("{i}. {n}：{v} 例".format(i=idx, n=row.get("name"), v=row.get("value")))
    if len(rows) > 15:
        lines.append("……其余 {n} 项已省略".format(n=len(rows) - 15))
    return "\n".join(lines)


def tool_result_for_llm(execution: Dict[str, Any]) -> str:
    """工具结果回填给模型时压缩体积，避免撑爆上下文。"""
    if not execution.get("ok"):
        return json.dumps({"ok": False, "error": execution.get("error")}, ensure_ascii=False)
    result = execution.get("result") or {}
    compact = {
        "ok": True,
        "name": execution.get("name"),
        "summary": execution.get("summary"),
        "filters": result.get("filters"),
    }
    if "rows" in result:
        compact["rows"] = result["rows"][:50]
    if "keywords" in result:
        compact["keywords"] = result["keywords"]
    if "total" in result:
        compact["total"] = result["total"]
    return json.dumps(compact, ensure_ascii=False)
