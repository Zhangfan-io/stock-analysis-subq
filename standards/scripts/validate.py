# -*- coding: utf-8 -*-
"""round_02 standards validator（零第三方依赖）。

用法（在 Stock_analysis_subq/ 下）：
  python standards/scripts/validate.py check decision_card standards/examples/card_002128_电投能源.json
  python standards/scripts/validate.py check prediction_ledger ../a-share-value-screen/output/round_02_pilot_2026-12-30/predictions_2026-12-30.json
  python standards/scripts/validate.py all        # 校验本目录 examples / rounds / pilot 账本

实现了 JSON Schema 的一个受控子集（type/required/properties/enum/const/pattern/数值范围/items/$ref/allOf/if-then），
足够校验 standards/schemas/ 下的四个 schema；不追求完整 JSON Schema 兼容。
另外对 decision_card 做"公式语义"校验（概率和=1、情景回报/年化、加权年化、买入价公式、BUY 条件）。
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

STANDARDS_DIR = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = STANDARDS_DIR / "schemas"
SCHEMA_FILES = {
    "decision_card": "decision_card.schema.json",
    "prediction_ledger": "prediction_ledger.schema.json",
    "report_frontmatter": "report_frontmatter.schema.json",
    "round_manifest": "round_manifest.schema.json",
}
TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "null": type(None),
}


def _is_type(value, t: str) -> bool:
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    py = TYPES.get(t)
    return isinstance(value, py) if py else False


def _resolve_ref(ref: str, root: dict) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"only local refs supported: {ref}")
    node = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def validate(instance, schema: dict, root: dict | None = None, path: str = "$") -> list[str]:
    """返回错误列表；空列表 = 通过。"""
    if root is None:
        root = schema
    errs: list[str] = []
    if "$ref" in schema:
        return validate(instance, _resolve_ref(schema["$ref"], root), root, path)

    t = schema.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        if not any(_is_type(instance, x) for x in ts):
            return [f"{path}: 类型应为 {ts}，实际 {type(instance).__name__}"]
    if "const" in schema and instance != schema["const"]:
        errs.append(f"{path}: 必须为 {schema['const']!r}，实际 {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errs.append(f"{path}: 必须属于 {schema['enum']}，实际 {instance!r}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errs.append(f"{path}: 字符串长度 < {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errs.append(f"{path}: 不匹配模式 {schema['pattern']}（实际 {instance!r}）")
    if _is_type(instance, "number"):
        if "minimum" in schema and instance < schema["minimum"]:
            errs.append(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errs.append(f"{path}: {instance} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errs.append(f"{path}: {instance} <= exclusiveMinimum {schema['exclusiveMinimum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errs.append(f"{path}: 元素数 < {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errs.append(f"{path}: 元素数 > {schema['maxItems']}")
        if "items" in schema and isinstance(schema["items"], dict):
            for i, item in enumerate(instance):
                errs.extend(validate(item, schema["items"], root, f"{path}[{i}]"))
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errs.append(f"{path}: 缺少必填字段 {key!r}")
        if "minProperties" in schema and len(instance) < schema["minProperties"]:
            errs.append(f"{path}: 字段数 < {schema['minProperties']}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in instance:
                errs.extend(validate(instance[key], sub, root, f"{path}.{key}"))
        ap = schema.get("additionalProperties")
        if ap is False:
            for key in instance:
                if key not in props:
                    errs.append(f"{path}: 不允许的字段 {key!r}")
        elif isinstance(ap, dict):
            for key, val in instance.items():
                if key not in props:
                    errs.extend(validate(val, ap, root, f"{path}.{key}"))
    for sub in schema.get("allOf", []):
        if isinstance(sub, dict) and "if" in sub and "then" in sub:
            if not validate(instance, sub["if"], root, path):
                errs.extend(validate(instance, sub["then"], root, path))
        elif isinstance(sub, dict):
            errs.extend(validate(instance, sub, root, path))
    if "if" in schema and "then" in schema:
        if not validate(instance, schema["if"], root, path):
            errs.extend(validate(instance, schema["then"], root, path))
    return errs


def _ann(total_return_pct: float, years: float) -> float:
    return ((1 + total_return_pct / 100.0) ** (1.0 / years) - 1.0) * 100.0


def decision_card_semantic_errors(doc: dict) -> list[str]:
    """对决策卡做公式级校验：概率和、情景回报、加权年化、买入价、BUY 条件。"""
    errs: list[str] = []
    price = float(doc.get("price") or 0)
    years = float(doc.get("horizon_years") or 0)
    if price <= 0 or years <= 0:
        return ["price / horizon_years 必须 > 0"]
    sc = doc.get("scenarios") or {}
    probs = []
    weighted_total = 0.0
    for name in ("bear", "base", "bull"):
        s = sc.get(name) or {}
        p = float(s.get("probability", 0))
        probs.append(p)
        end_v = float(s.get("end_value", 0))
        div = float(s.get("dividends_total", 0))
        calc_total = ((end_v + div) / price - 1.0) * 100.0
        if abs(calc_total - float(s.get("total_return_pct", 0))) > 0.25:
            errs.append(f"scenarios.{name}.total_return_pct={s.get('total_return_pct')} 与公式值 {calc_total:.2f} 不符")
        calc_ann = _ann(calc_total, years)
        if abs(calc_ann - float(s.get("annualized_pct", 0))) > 0.25:
            errs.append(f"scenarios.{name}.annualized_pct={s.get('annualized_pct')} 与公式值 {calc_ann:.2f} 不符")
        weighted_total += p * (end_v + div)
    if abs(sum(probs) - 1.0) > 0.001:
        errs.append(f"三情景概率之和 = {sum(probs):.4f}，应为 1")
    w_cum = (weighted_total / price - 1.0) * 100.0
    w_ann = _ann(w_cum, years)
    if abs(w_ann - float(doc.get("weighted_annualized_pct", 0))) > 0.25:
        errs.append(f"weighted_annualized_pct={doc.get('weighted_annualized_pct')} 与概率加权总回收推导值 {w_ann:.2f} 不符")
    buy_price = doc.get("buy_price")
    hurdle = float(doc.get("hurdle_new_pct", 15))
    if buy_price is not None:
        calc_buy = weighted_total / ((1 + hurdle / 100.0) ** years)
        tol = max(0.05, abs(calc_buy) * 0.004)
        if abs(float(buy_price) - calc_buy) > tol:
            errs.append(f"buy_price={buy_price} 与公式（{weighted_total:.2f} ÷ (1+{hurdle}%)^{years:g} = {calc_buy:.2f}）不符")
    if doc.get("action") == "BUY":
        if doc.get("evidence_grade") != "A":
            errs.append("action=BUY 要求 evidence_grade=A")
        if buy_price is None or price > float(buy_price) * 1.005:
            errs.append(f"action=BUY 但 price={price} 高于 buy_price={buy_price}（应改为 WAIT/HOLD）")
        if doc.get("position_cap_pct") is None:
            errs.append("action=BUY 必须给出 position_cap_pct（受 POLICY 约束）")
    return errs


def check_file(schema_name: str, path: Path, semantic: bool = True) -> list[str]:
    schema = json.loads((SCHEMAS_DIR / SCHEMA_FILES[schema_name]).read_text(encoding="utf-8"))
    data = json.loads(path.read_text(encoding="utf-8"))
    errs = validate(data, schema)
    if semantic and schema_name == "decision_card" and not errs:
        errs.extend(decision_card_semantic_errors(data))
    return errs


def _pilot_path() -> Path:
    return STANDARDS_DIR.parents[1] / "a-share-value-screen" / "output" / "round_02_pilot_2026-12-30"


def cmd_all() -> int:
    rc = 0
    jobs: list[tuple[str, Path]] = []
    for p in sorted((STANDARDS_DIR / "examples").glob("card_*.json")):
        jobs.append(("decision_card", p))
    jobs.append(("prediction_ledger", _pilot_path() / "predictions_2026-12-30.json"))
    jobs.append(("round_manifest", STANDARDS_DIR / "rounds" / "2026-12-30" / "manifest.json"))
    fm = STANDARDS_DIR / "examples" / "report_frontmatter_example.json"
    if fm.exists():
        jobs.append(("report_frontmatter", fm))
    for schema_name, p in jobs:
        if not p.exists():
            print(f"[SKIP] {schema_name}: 文件不存在 {p}")
            continue
        errs = check_file(schema_name, p)
        tag = "OK  " if not errs else "FAIL"
        print(f"[{tag}] {schema_name}: {p.name}" + ("" if not errs else f" — {len(errs)} 个错误"))
        for e in errs[:20]:
            print("       -", e)
        rc = rc or (1 if errs else 0)
    return rc


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "all":
        return cmd_all()
    if argv[0] == "check" and len(argv) >= 3:
        schema_name, file_path = argv[1], Path(argv[2])
        if schema_name not in SCHEMA_FILES:
            print(f"未知 schema: {schema_name}（可选 {list(SCHEMA_FILES)}）")
            return 2
        errs = check_file(schema_name, file_path)
        if errs:
            print(f"[FAIL] {schema_name}: {file_path.name} — {len(errs)} 个错误")
            for e in errs:
                print("  -", e)
            return 1
        print(f"[OK] {schema_name}: {file_path.name}")
        return 0
    print("用法: validate.py all | validate.py check <schema> <file>")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
