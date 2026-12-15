"""이미 만든 history.json 줄에 R(차주)을 채운다(2026-12-15, 한 번 돌리는 도구).

평가사 사이트에는 다시 묻지 않는다. 디스크에 받아 둔 목록(output/pdf/listings.json)과 PDF만 읽는다.
과거채우기와 동시에 돌리면 history.json 을 서로 덮으므로, 과거채우기를 멈춘 뒤 돌린다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

import evidence as E
import run_daily as R


def bare(s) -> str:
    return re.sub(r"\s+|㈜|\(주\)|\(유\)|주식회사", "", str(s or ""))


def main():
    ev = E.Evidence()
    disk = ev._load_lists()
    by_name: dict[str, dict[str, dict]] = {}
    for key, v in disk.items():
        src, spc = key.split(":", 1)
        by_name.setdefault(bare(spc), {})[src] = v["data"]

    # 네트워크 없이 디스크 목록만 쓴다(날짜가 지난 목록도)
    ev._listing_src = lambda spc, src: by_name.get(bare(spc), {}).get(src, {"nice_table": [], "docs": [], "errors": []})
    ev._listing_kr = lambda spc, f: {"nice_table": [], "docs": [], "errors": []}
    ev.read = _offline_read(ev.read)

    hist = R.load_json(R.HIST, {})
    todo = [(d, r) for d in sorted(hist, reverse=True) for r in hist[d] if "R" not in r]
    print("채울 줄", len(todo), flush=True)
    found, t0 = 0, time.time()
    for i, (d, r) in enumerate(todo, 1):
        try:
            res = ev.for_issue(r["A"], r.get("B") or "ABSTB", r["F"], r["G"])
            S = [res[s] for s in E.SOURCES]
            r["R"] = next((x.get("borrower") for x in [s["match"] for s in S] + [s["latest"] for s in S]
                           if x and x.get("borrower")), None)
        except Exception as e:  # noqa: BLE001
            r["R"] = None
            print("  실패", d, r["A"], e, flush=True)
        found += bool(r["R"])
        if i % 200 == 0:
            R.save_json(R.HIST, dict(sorted(hist.items())))
            print(f"  {i}/{len(todo)} 찾음 {found} ({time.time() - t0:.0f}초)", flush=True)
    R.save_json(R.HIST, dict(sorted(hist.items())))
    print(f"끝. {len(todo)}줄 중 차주 찾음 {found}", flush=True)


def _offline_read(read):
    def f(doc):
        base = os.path.join(E.PDF_DIR, doc["src"], E._safe(doc["id"]).removesuffix(".pdf"))
        if not (os.path.exists(base + ".json") or os.path.exists(base + ".pdf")):
            return None          # 받아 두지 않은 문서는 내려받지 않는다
        return read(doc)
    return f


if __name__ == "__main__":
    sys.exit(main())
