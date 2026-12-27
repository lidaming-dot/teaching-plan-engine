"""新增的文件与数据边界。缩小到一个作用域和单一版本，再交给原始图算法。"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re

from .catalog import CAPABILITIES
from .contracts import Budget

MAX_BYTES = 128 * 1024
OUTPUTS = {cap.output_kind for cap in CAPABILITIES}
INPUTS = set().union(*(c.required_input_kinds | c.optional_input_kinds for c in CAPABILITIES))
_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")


class PlanError(ValueError):
    """一份无法安全地离线重放的计划。"""


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise PlanError("JSON 对象中有重复字段。")
        obj[key] = value
    return obj


def _number_error(_):
    raise PlanError("JSON 不接受非有限数字。")


def load_plan(path: str | Path) -> dict:
    """读取单个 UTF-8 JSON。拒绝重复键、过大文件和不可表示的结构。"""
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise PlanError("计划文件需在 128 KiB 以内。")
        plan = json.loads(
            data.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=_number_error
        )
        if not isinstance(plan, dict):
            raise PlanError("计划的最外层须为 JSON 对象。")
        # 不依赖各 Python 版本的 JSON 递归限制。合法输入最多嵌套七层容器。
        pending = [(plan, 1)]
        while pending:
            item, depth = pending.pop()
            if depth > 8:
                raise PlanError("计划嵌套过深。")
            values = item.values() if isinstance(item, dict) else item
            pending.extend((v, depth + 1) for v in values if isinstance(v, (dict, list)))
        return plan
    except PlanError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise PlanError("无法读取计划，请检查文件和 UTF-8 JSON 格式。") from exc


def _object(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(
        optional
    ):
        raise PlanError("对象字段缺失或未在格式中定义，请核对示例。")


def _array(value, maximum, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise PlanError(f"列表长度需在 {minimum} 到 {maximum} 之间。")
    return value


def _label(value):
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise PlanError("标识需以英文字母开头，最多 48 个字母、数字、下划线或连字符。")
    return value


def _binding(value):
    return tuple(_label(item) for item in _array(value, 3, 3))


def number(value, name, upper):
    if type(value) not in (float, int) or not 0 <= value <= upper or not math.isfinite(value):
        raise PlanError(f"{name}需为 0 到 {upper} 之间的有限数字。")
    return value


def _candidate(graph):
    _object(graph, ("nodes", "edges"))
    for node in _array(graph["nodes"], len(CAPABILITIES), 1):
        _object(node, ("id", "task", "inputs", "output"), ("awaits",))
        _label(node["id"])
        _label(node["task"])
        _binding(node["output"])
        for key in ("inputs", "awaits"):
            for item in _array(node.get(key, []), len(INPUTS)):
                _binding(item)
    for pair in _array(graph["edges"], 64):
        for endpoint in _array(pair, 2, 2):
            _label(endpoint)


def validate(plan: dict) -> Budget:
    """先校验通用格式。候选间的语义差异留给后续修复和筛选。"""
    _object(plan, ("scope", "resources", "goals", "candidates", "risk", "limits"))
    scope = _label(plan["scope"])
    goals = [_label(x) for x in _array(plan["goals"], len(OUTPUTS), 1)]
    if not set(goals) <= OUTPUTS or len(set(goals)) != len(goals):
        raise PlanError("交付目标需来自能力目录并且互不重复。")
    seen = set()
    for item in _array(plan["resources"], len(INPUTS)):
        _object(item, ("artifact", "state"), ("count",))
        kind, owner, version = _binding(item["artifact"])
        if owner != scope or version != "v1" or kind not in INPUTS or kind in seen:
            raise PlanError("外部资源须在当前作用域和 v1 版本内，每种已知输入只能出现一次。")
        seen.add(kind)
        if item["state"] not in ("available", "waiting"):
            raise PlanError("外部资源状态须为 available 或 waiting。")
        count = item.get("count", 1)
        if type(count) is not int or not 1 <= count <= 1000:
            raise PlanError("外部资源数量须为 1 到 1000 的整数。")
    for graph in _array(plan["candidates"], 8, 1):
        _candidate(graph)
    limits = plan["limits"]
    _object(limits, ("max_logical_calls", "max_physical_attempts", "max_tokens"))
    if any(type(n) is not int or not 0 <= n <= 10**9 for n in limits.values()):
        raise PlanError("调用和令牌上限须为非负整数，最大 10 亿。")
    risk = plan["risk"]
    _object(risk, ("nodes", "propagation", "hold_penalty"))
    number(risk["propagation"], "传播概率", 1)
    number(risk["hold_penalty"], "暂缓代价", 10)
    nodes = risk["nodes"]
    _object(nodes, goals, OUTPUTS)
    for kind, item in nodes.items():
        _object(item, ("error", "weight"), ("retry_cost",))
        number(item["error"], "固有缺陷率", 1)
        number(item.get("retry_cost", 0), "重试成本", 1000)
        weight = number(item["weight"], "交付权重", 1000)
        if (weight > 0) != (kind in goals) or 0 < weight < 1e-6:
            raise PlanError("仅交付目标使用正权重，最小正权重为 0.000001。")
    return Budget(**limits)
