# -*- coding: utf-8 -*-
"""拉取系统预设清单（指数成分 + 典型基金重仓 A 股），写到 ``data/preset_lists/*.json``。

- 指数：中证指数官网公开成分表（沪深300 / 上证50 / 上证180 / 中证红利 / 红利低波100）。
- 基金：天天基金 F10 前十大重仓（几只典型主动基金），取并集按出现次数排序，得到「可追随的基金重仓」。
本脚本只做数据抓取 + 落盘快照；不修改 app.db。之后运行 ``scripts/seed_preset_lists.py`` 才会写清单到数据库。
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "preset_lists"
OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://www.csindex.com.cn/"}

INDEX_PRESETS = [
    {"id": "hs300", "name": "沪深300", "symbol": "000300", "aliases": [], "desc": "沪深300 指数成分股（系统预设，只读；可复制为我的清单）"},
    {"id": "sse50", "name": "上证50", "symbol": "000016", "aliases": [], "desc": "上证50 指数成分股（系统预设，只读）"},
    {"id": "sse180", "name": "上证180", "symbol": "000010", "aliases": [], "desc": "上证180 指数成分股（系统预设，只读）"},
    {"id": "csi_dividend", "name": "中证红利", "symbol": "000922", "aliases": ["000015"], "desc": "中证红利指数成分股（系统预设，只读）"},
    {"id": "dividend_lowvol", "name": "红利低波100", "symbol": "930955", "aliases": ["H30269"], "desc": "红利低波100 指数成分股（系统预设，只读）"},
]

# 典型主动基金（仅取前十大重仓 A 股，按被这些基金持有次数排序；不是推荐买入）
FUNDS = [
    ("005827", "易方达蓝筹精选混合A"),
    ("260108", "景顺长城新兴成长混合A"),
    ("163406", "兴全合润混合A"),
    ("161005", "富国天惠成长混合A"),
    ("110011", "易方达优质精选混合"),
    ("007119", "睿远成长价值混合A"),
    ("110022", "易方达消费行业股票"),
    ("270002", "广发稳健增长混合A"),
]


def _fetch(url: str, *, params=None, headers=None, timeout=20, retries=4) -> requests.Response:
    last = None
    for i in range(retries):
        try:
            r = requests.get(url, params=params, headers=headers or UA, timeout=timeout)
            if r.status_code == 200 and len(r.content) > 500:
                return r
            last = RuntimeError(f"HTTP {r.status_code} len={len(r.content)}")
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"fetch failed: {url} ({last})")


def fetch_index(symbol: str) -> tuple[list[dict], str]:
    url = f"https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/{symbol}cons.xls"
    import pandas as pd

    r = _fetch(url, timeout=30, retries=5)
    df = pd.read_excel(io.BytesIO(r.content), dtype=str)
    cols = list(df.columns)
    if len(cols) < 6:
        raise RuntimeError(f"unexpected columns for {symbol}: {cols}")
    date_col, name_col, code_col, stock_name_col = cols[0], cols[2], cols[4], cols[5]
    out: list[dict] = []
    seen: set[str] = set()
    for _, row in df.iterrows():
        code = re.sub(r"\D", "", str(row[code_col] or "")).zfill(6)
        if not code or code in seen:
            continue
        seen.add(code)
        out.append({"code": code, "name": str(row[stock_name_col] or "").strip()})
    raw_date = re.sub(r"\D", "", str(df[date_col].iloc[0] or "")) if len(df) else ""
    as_of = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}" if len(raw_date) >= 8 else date.today().isoformat()
    return out, as_of


def fetch_fund_heavy() -> tuple[list[dict], list[str]]:
    counter: dict[str, dict] = {}
    used_funds: list[str] = []
    for code, name in FUNDS:
        try:
            r = _fetch(
                "https://fundf10.eastmoney.com/FundArchivesDatas.aspx",
                params={"type": "jjcc", "code": code, "topline": "10", "year": "2025", "month": ""},
                headers={"User-Agent": UA["User-Agent"], "Referer": "https://fundf10.eastmoney.com/"},
                timeout=20,
                retries=2,
            )
        except Exception as exc:  # noqa: BLE001
            print("  fund fail", code, name, str(exc)[:80])
            continue
        text = r.text
        # 取第一张持仓表（最新报告期）；只保留 A 股 6 位代码，跳过港股 5 位
        m = re.search(r"<tbody>(.*?)</tbody>", text, re.S)
        if not m:
            continue
        got = 0
        for row in re.findall(r"<tr>(.*?)</tr>", m.group(1), re.S):
            cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            if len(cells) < 4:
                continue
            c = cells[1].strip()
            if not re.fullmatch(r"\d{6}", c):
                continue
            nm = cells[2].strip()
            rec = counter.setdefault(c, {"code": c, "name": nm, "count": 0, "funds": []})
            rec["count"] += 1
            rec["funds"].append(name)
            got += 1
        if got:
            used_funds.append(name)
    rows = sorted(counter.values(), key=lambda x: (-x["count"], x["code"]))[:50]
    rows.sort(key=lambda x: (-x["count"], x["code"]))
    return rows, used_funds


def main() -> int:
    today = date.today().isoformat()
    ok = True
    for spec in INDEX_PRESETS:
        got = None
        as_of = ""
        used = ""
        for sym in [spec["symbol"], *spec.get("aliases", [])]:
            try:
                items, as_of = fetch_index(sym)
                if len(items) >= 20:
                    got, used = items, sym
                    break
            except Exception as exc:  # noqa: BLE001
                print("  index fail", spec["name"], sym, str(exc)[:100])
        if not got:
            print("FAILED", spec["name"])
            ok = False
            continue
        payload = {
            "id": spec["id"], "name": spec["name"], "description": spec["desc"],
            "kind": "index", "index_code": used, "as_of": as_of or today,
            "source": f"中证指数官网成分表（{used}）", "fetched_at": today,
            "constituents": got,
        }
        (OUT / f"{spec['id']}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print("ok", spec["name"], len(got), "as_of", payload["as_of"], "symbol", used)
    rows, used_funds = fetch_fund_heavy()
    if rows:
        payload = {
            "id": "fund_heavy", "name": "可追随的基金重仓",
            "description": "典型主动基金前十大重仓 A 股并集（按持有基金数排序，最多 50 只；系统预设，只读）",
            "kind": "fund_holdings", "as_of": "2025-12-31", "source": "天天基金 F10 前十大重仓（2025 年报告期）",
            "fetched_at": today, "funds": used_funds,
            "constituents": [{"code": r["code"], "name": r["name"], "held_by": r["count"], "funds": r["funds"]} for r in rows],
        }
        (OUT / "fund_heavy.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print("ok 可追随的基金重仓", len(rows), "funds", len(used_funds))
    else:
        print("WARN no fund holdings fetched")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
