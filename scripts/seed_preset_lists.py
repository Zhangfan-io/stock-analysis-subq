# -*- coding: utf-8 -*-
"""把 ``data/preset_lists/*.json`` 快照写入股票库 + 系统清单（stock_lists.source='preset'）。

幂等：按清单名称更新成分；不删除用户自建清单；不写报告/持仓/提醒。
用法：``python scripts/seed_preset_lists.py [--replace]``；--replace 才会覆盖已存在的预设清单成分。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.database import SessionLocal, init_schema  # noqa: E402
from app.models import Stock as StockModel  # noqa: E402
from app.models import StockList as StockListModel  # noqa: E402
from app.models import StockListItem  # noqa: E402

PRESET_DIR = ROOT / "data" / "preset_lists"


def _industry_map() -> dict[str, str]:
    out: dict[str, str] = {}
    for p in (ROOT / "data" / "stock_industry.csv",):
        if not p.exists():
            continue
        with p.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                code = (row.get("code") or "").strip()
                ind = (row.get("industry") or "").strip()
                if code and ind:
                    out[code] = ind
    return out


def _market_of(code: str) -> str:
    if code.startswith(("60", "68", "9")):
        return "SH" if code.startswith(("60", "68")) else "BJ"
    if code.startswith(("00", "30")):
        return "SZ"
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replace", action="store_true", help="覆盖已存在预设清单的成分")
    args = ap.parse_args(argv)
    files = sorted(PRESET_DIR.glob("*.json"))
    if not files:
        print("没有 data/preset_lists/*.json，请先运行 scripts/fetch_preset_lists.py")
        return 1
    init_schema()
    db = SessionLocal()
    try:
        imap = _industry_map()
        all_codes: set[str] = set()
        specs = []
        for p in files:
            d = json.loads(p.read_text(encoding="utf-8"))
            rows = d.get("constituents") or []
            specs.append((p.name, d, rows))
            all_codes.update(str(r["code"]) for r in rows)
        existing = {s.code: s for s in db.scalars(select(StockModel).where(StockModel.code.in_(all_codes))).all()}
        created_stocks = 0
        for fname, d, rows in specs:
            for r in rows:
                code = str(r["code"])
                if code in existing:
                    continue
                st = StockModel(code=code, name=str(r.get("name") or code), market=_market_of(code), industry=imap.get(code))
                db.add(st)
                existing[code] = st
                created_stocks += 1
        db.flush()
        for fname, d, rows in specs:
            name = str(d.get("name") or d.get("id"))
            desc = str(d.get("description") or "系统预设清单")
            src = f"preset:{d.get('kind', 'preset')} · {d.get('as_of', '')} · {d.get('source', '')}"
            lst = db.scalar(select(StockListModel).where(StockListModel.name == name))
            if lst is not None and lst.source != "preset":
                print(f"跳过：已存在同名自建清单「{name}」，请改名后再 seed")
                continue
            if lst is None:
                lst = StockListModel(name=name, description=desc, source="preset")
                db.add(lst)
                db.flush()
            else:
                lst.description = desc
                lst.source = "preset"
                if args.replace:
                    for link in list(lst.items):
                        db.delete(link)
                    db.flush()
            have = {link.stock_id for link in lst.items}
            added = 0
            for r in rows:
                st = existing.get(str(r["code"]))
                if st is None or not st.id:
                    continue
                if st.id in have:
                    continue
                db.add(StockListItem(stock_list_id=lst.id, stock_id=st.id))
                have.add(st.id)
                added += 1
            print(f"ok {name}: +{added} 只（清单共 {len(have)} 只）")
        db.commit()
        print(f"done: stocks +{created_stocks}; date={date.today().isoformat()}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
