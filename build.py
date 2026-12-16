"""발행일 하루치 KOFIA 발행 목록 -> 시공사 신용공여 판정 -> 장부 A~Q 줄.

판정(CLAUDE.md 'SPC 분류 DB'·'대상 선별'):
  예       : 평가사 PDF의 등급 근거(NICE 평가근거 / 한신평 주요 평가요소)에 시공사 이름이 나온다.
  아니오   : 등급 근거가 있는데 시공사가 없다(은행 정기예금·매입보장 등), 또는 카드대금 건.
  확인 필요: 두 평가사 모두에서 등급 근거를 못 찾았다.
채우기(CLAUDE.md '열별 채우는 방법'):
  장부에 있는 SPC이고 시공사가 같으면 D·O·P는 장부의 직전 줄 표현을 그대로 쓴다(사용자 문체 유지).
  C·E·I는 회차마다 바뀌므로 이번 회차 PDF에서 읽는다. K는 KOFIA의 SPC 등급((sf) 제거).
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass, field

import pandas as pd

from evidence import SOURCES, Evidence
from rates import norm_spc, rate_range

# 평가사 표기 -> 장부 표기
BUILDER_ALIAS = {
    "에이치디씨현대산업개발": "아이파크현대산업개발㈜", "HDC현대산업개발": "아이파크현대산업개발㈜",
    "GS건설": "지에스건설㈜", "DL이앤씨": "디엘이앤씨㈜", "DL건설": "디엘건설㈜",
    "SK에코플랜트": "에스케이에코플랜트㈜", "HL디앤아이한라": "에이치엘디앤아이한라㈜",
    "KCC건설": "㈜케이씨씨건설", "IS동서": "아이에스동서㈜", "포스코건설": "㈜포스코이앤씨",
}
ARRANGER_ALIAS = {
    "KB증권": "케이비증권㈜", "비엔케이투자증권": "㈜BNK투자증권", "BNK투자증권": "㈜BNK투자증권",
    "SK증권": "에스케이증권㈜", "IBK투자증권": "아이비케이투자증권㈜", "NH투자증권": "엔에이치투자증권㈜",
    "DB금융투자": "DB증권㈜", "iM증권": "㈜아이엠증권",
}
EXCLUDE_WORDS = ("카드",)   # 카드대금·카드이용대금·카드매출채권 등(사용자: 카드 관련 건 제외)


def ju(s) -> str:
    """'(주)' -> '㈜', 공백 정리."""
    return re.sub(r"\s+", " ", str(s or "").replace("(주)", "㈜")).strip()


def bare(s) -> str:
    return re.sub(r"\s+|㈜|\(주\)|\(유\)|주식회사", "", str(s or ""))


# 이름이 바뀐 같은 시공사(옛 이름 -> 새 이름). J 칸은 그때 문서의 이름 그대로 두고, 장부 직전 줄과 비교할 때만 같은 회사로 본다.
# 과거채우기는 최근 줄을 '직전 줄'로 보므로 이름 변경 전 날짜가 모두 노란색이 됐다(2026-12-14, 55칸).
FORMER_NAMES = {"한라": "에이치엘디앤아이한라", "한화건설": "한화", "효성": "효성중공업"}


def same_company(a, b) -> bool:
    x, y = bare(a), bare(b)
    return x == y or FORMER_NAMES.get(x) == y or FORMER_NAMES.get(y) == x


# 시공사 말고 등급을 좌우할 수 있는 신용보강(2026-12-16 케이아이에스춘천집단2호: 포스코이앤씨 보증 건이
# 건설공제조합 보증·NH투자증권 매입보장으로 A1이 되어 포스코 등급이 오른 것처럼 보였다)
_ENH_ORG = (r"((?:㈜|\(주\))?[가-힣A-Za-z0-9]{1,20}(?:증권|은행|캐피탈|생명|화재|손해보험|금융지주)(?:㈜|\(주\))?"
            r"|건설공제조합|전문건설공제조합|주택도시보증공사|HUG|신용보증기금|서울보증보험|에스지아이서울보증)")
_ENH_WORD = r"(매입\s*보장|매입\s*약정|매입\s*확약|인수\s*약정|인수\s*확약|신용\s*공여|지급\s*보증|채무이행\s*지급보증|보증)"
_ENH_RE = re.compile(_ENH_ORG + r"[^/]{0,12}?" + _ENH_WORD)


RATING_ORDER = {k: i for i, k in enumerate(["A1", "A2+", "A2", "A2-", "A3+", "A3", "A3-", "B+", "B", "B-", "C", "D"])}


def other_enhancers(factors: list[str], builder: str | None) -> list[str]:
    """등급 근거 문장 중 시공사가 아닌 금융기관·보증기관의 보강 주체 이름."""
    out = []
    b = bare(builder)
    for f in factors:
        for m in _ENH_RE.finditer(f):
            org = m.group(1)
            if b and (b in bare(org) or bare(org) in b):
                continue
            name = re.sub(r"\s+", "", org)
            if name.startswith(("유동화", "본", "당", "동")):
                continue
            if name not in out:
                out.append(name)
    return out


def days_between(a: dt.date, b: dt.date) -> int:
    return (b - a).days


@dataclass
class Out:
    values: dict                       # 'A'..'Q'
    check: dict = field(default_factory=dict)   # 열 -> 사유(노란색)
    verdict: str = ""                  # 예 / 아니오 / 확인 필요
    reason: str = ""


class Builder:
    def __init__(self, ledger, evidence: Evidence | None = None):
        self.led = ledger
        self.ev = evidence or Evidence()
        self.builders = {bare(r["J"]): ju(r["J"]) for r in ledger.rows if r["J"]}
        for k, v in BUILDER_ALIAS.items():
            self.builders[bare(k)] = v
        self.arrangers = {bare(r["I"]): r["I"] for r in ledger.rows if r["I"] and "," not in r["I"]}
        for k, v in ARRANGER_ALIAS.items():
            self.arrangers[bare(k)] = v
        self.led_names = {norm_spc(r["A"]): r["A"] for r in ledger.rows}
        # 시공사별 평소 등급(SPC 표에서 가장 많은 등급): 시공사 외 보강으로 등급이 올라간 줄을 찾는 데 쓴다
        ks: dict[str, Counter] = {}
        for r in ledger.rows:
            if r.get("J") and r.get("K") in RATING_ORDER:
                ks.setdefault(bare(r["J"]), Counter())[r["K"]] += 1
        self.builder_k = {b: c.most_common(1)[0][0] for b, c in ks.items()}
        # 해마다 따로(시공사 등급은 바뀐다: 2020년 HDC A2+ -> 지금 A2). 장부 기록(history.json)에서 센다
        self.builder_k_year: dict[tuple[str, str], str] = {}
        try:
            import json, os
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "history.json"),
                      encoding="utf-8") as f:
                hist = json.load(f)
            ky: dict[tuple[str, str], Counter] = {}
            for d, rs in hist.items():
                for r in rs:
                    if r.get("J") and r.get("K") in RATING_ORDER and "K" not in (r.get("checks") or {}):
                        ky.setdefault((bare(r["J"]), d[:4]), Counter())[r["K"]] += 1
            self.builder_k_year = {k: c.most_common(1)[0][0] for k, c in ky.items() if sum(c.values()) >= 3}
        except (OSError, ValueError):
            pass

    def usual_rating(self, builder, day) -> str | None:
        b, y = bare(builder), str(day)[:4]
        return (self.builder_k_year.get((b, y)) or self.builder_k_year.get((b, str(int(y) - 1)))
                or self.builder_k.get(b))

    # ---- 시공사 찾기 ------------------------------------------------------
    def find_builder(self, text: str, extra: list[str] = ()) -> str | None:
        """등급 근거 문장에서 시공사 이름을 찾는다. ㈜가 붙은 전체 이름만 인정
        ('한화임팩트㈜'에서 '㈜한화'를 잡지 않도록)."""
        t = ju(text)
        names = dict(self.builders)
        for e in extra:
            if e:
                names.setdefault(bare(e), ju(e))
        hits = []
        for b, form in names.items():
            # '㈜이름' 뒤에는 조사·구두점만 올 수 있다('㈜한화의' O, '㈜한화건설' X)
            if len(b) >= 2 and re.search(rf"㈜{re.escape(b)}(?=$|[^가-힣A-Za-z0-9]|(?:의|등|이|가|와|과|은|는)(?![가-힣]))"
                                         rf"|(?<![가-힣A-Za-z0-9]){re.escape(b)}㈜", t):
                hits.append((t.find(b), form))
        return min(hits)[1] if hits else None

    def _says_no(self, res: dict) -> bool:
        """지금까지 본 평가사 문서만으로 '아니오'가 분명한가(그러면 남은 평가사는 묻지 않는다).
        근거 문서가 없거나 시공사가 보이면 False(다음 평가사도 본다)."""
        if norm_spc(res.get("spc") or "") in self.led_names:
            # SPC 표에 있는(시공사 건이었던) SPC는 끝까지 다 본다. 평가사마다 근거를 따로 적기도 한다
            # (2026-11-04 모니모용산제이차: 한기평 문서엔 삼성증권만, 한신평 문서엔 현대건설도)
            return False
        docs = _judge_docs([res[s] for s in SOURCES])
        if not docs or not all(d.get("factors") for d in docs):
            return False
        d = {"factors": [f for x in docs for f in x["factors"]], "builder": docs[0].get("builder")}
        text = " / ".join(d["factors"])
        if any(w in text for w in EXCLUDE_WORDS):
            return True
        extra = [d.get("builder")] + [r.get("시공사") for r in res["nice_table"] if isinstance(r.get("시공사"), str)]
        return self.find_builder(text, extra) is None

    def checked_credit(self, p: str, builder: str) -> str | None:
        """앞 줄 신용보강 문장 p 를 시공사 이름으로 확인한다.
        - 시공사 이름이 그대로 있거나, 같은 회사의 다른 표기(예: 'DL건설㈜')면 그대로
        - 이름이 한두 글자만 틀렸으면(장부 오타, 예: '아이파크현대산업개잘㈜') 고쳐서
        - 그 밖(다른 회사 이름 등)은 None -> 평가 문서에서 다시 찾는다"""
        b = bare(builder)
        if b in bare(p):
            return p
        if any(bare(k) in bare(p) for k, v in BUILDER_ALIAS.items() if bare(v) == b):
            return p
        for m in re.finditer(r"㈜?([가-힣A-Za-z0-9]{2,})(?:㈜|\(주\))", ju(p)):
            name = m.group(1)
            if abs(len(name) - len(b)) <= 1 and len(b) >= 4 and _edit_distance(name, b) <= 2                     and (name[:2] == b[:2] or name[-2:] == b[-2:]):
                return ju(p).replace(name, b, 1)
        return None

    def ledger_arranger(self, s) -> str | None:
        if not s:
            return None
        return self.arrangers.get(bare(s), ju(s))

    # ---- 한 건 ------------------------------------------------------------
    def build(self, issue: pd.Series, trades: pd.DataFrame, before_row: int | None = None) -> Out:
        kind, name = issue["kind"], issue["name"]
        F, G = issue["issue_date"], issue["maturity"]
        led_name = self.led_names.get(norm_spc(name))
        prior = self.led.autofill(led_name, before_row) if led_name else None
        prior = prior if prior and prior.found else None

        ev = self.ev.for_issue(name, kind, F, G, skip_kis=self._says_no)
        S = [ev[s] for s in SOURCES]          # NICE, 한기평, 한신평 순서
        kis = ev["kis"]
        docs = _judge_docs(S)
        factors = [f for d in docs for f in d.get("factors", [])]
        site_builders = [d.get("builder") for d in docs] + [r.get("시공사") for r in ev["nice_table"]
                                                            if isinstance(r.get("시공사"), str)]
        ftext = " / ".join(factors)
        builder = self.find_builder(ftext, site_builders) if factors else None

        if factors and any(w in ftext for w in EXCLUDE_WORDS):
            verdict, reason = "아니오", "카드대금 건"
        elif builder:
            verdict, reason = "예", f"등급 근거: {factors[0]}"
        elif factors:
            verdict, reason = "아니오", f"등급 근거: {factors[0]}"
        elif prior:
            verdict, reason = "예", "평가사 문서 없음, 장부의 같은 SPC로 판정"
            builder = prior.values["J"]
        else:
            verdict, reason = "확인 필요", "평가사 문서를 찾지 못함"

        o = Out(values={}, verdict=verdict, reason=reason)
        if verdict == "아니오":
            return o
        v, chk = o.values, o.check

        # A·B
        v["A"] = led_name or ju(name)
        v["B"] = kind
        # C·E: 회차·발행금액(이번 회차 문서)
        # C·E: 평가 문서 회차표에서(사용자 2026-11-19: 회차가 조금 달라도 채우고, 모르면 공란. KOFIA 거래량은 발행액이 아니다)
        #  1) 발행일·만기가 맞는 회차(휴일로 며칠 밀린 것 포함)  2) 발행일만 같은 회차  3) 없으면 C·E 공란
        exact = next((r["series"] for r in S if r["series"]), None)
        series = exact or next((r["loose"] for r in S if r.get("loose")), None) or []
        notes = []
        if series:
            # 같은 날·같은 만기 회차가 여럿이면(예: 2-1, 2-2) 장부처럼 첫 회차 한 줄로 쓰고 비고에 남긴다
            s0 = series[0]
            v["C"] = f"제{s0['series']}회차"
            v["E"] = int(s0["amount"]) if float(s0["amount"]).is_integer() else round(s0["amount"], 2)
            others = list(dict.fromkeys(s["series"] for s in series[1:] if s["series"] != s0["series"]))
            if others and exact:
                notes.append("같은 만기 회차 함께 발행: " + ", ".join(f"제{x}회차" for x in others))
        else:
            v["C"] = v["E"] = None
            notes.append("평가 문서에 이번 발행 회차가 없어 회차·발행액 공란")
        # D
        if prior and prior.values.get("D"):
            v["D"] = prior.values["D"]
        else:
            # 유형 이름은 NICE -> 한신평 -> 한기평 순(장부 값은 NICE 표기를 따라 왔다. 2026-11-22 비교 시험)
            v["D"] = asset_type(sorted(docs, key=lambda d: {"nice": 0, "kis": 1}.get(d.get("src"), 2)))
            if not v["D"]:
                chk["D"] = "유동화 유형 확인 필요"
        # F·G·H
        v["F"], v["G"] = F, G
        v["H"] = days_between(F, G)
        # I: 이번 회차 문서의 주관회사(NICE 우선)
        arr = [d.get("arranger") for d in [r["match"] for r in S] + [r["latest"] for r in S] if d]
        v["I"] = self.ledger_arranger(next((a for a in arr if a), None))
        if not v["I"] and prior:
            v["I"] = prior.values["I"]
            chk["I"] = "평가 문서에 주관회사 없음, 장부 직전 줄 값"
        elif not v["I"]:
            chk["I"] = "주관회사 확인 필요"
        # J
        v["J"] = builder
        same_builder = prior and same_company(prior.values.get("J"), builder)
        if prior and not same_builder:
            chk["J"] = f"장부 직전 줄 시공사({prior.values.get('J')})와 다름"
        # K: SPC 등급(KOFIA)
        # K: 이번 회차 평가등급(평가사) -> 없으면 KOFIA 등급. KOFIA 등급 열은 가끔 틀린다(2026-09-14 A2- 사례)
        rt = trades["rating"].dropna().astype(str)
        k_kofia = re.sub(r"\s*\(sf\)\s*", "", rt.mode().iloc[0]) if len(rt) else None
        k_agency = [s["rating"] for r in S for s in (r["series"] or r.get("loose") or [])]
        v["K"] = k_agency[0] if k_agency else k_kofia
        if not v["K"]:
            chk["K"] = "등급 없음"
        elif len(set(k_agency)) > 1:
            chk["K"] = f"평가사 등급이 다름: {', '.join(dict.fromkeys(k_agency))}"
        else:
            # 등급이 그 시공사의 평소 등급보다 높고, 시공사 말고 금융기관·보증기관 보강이 있으면 노란색
            usual = self.usual_rating(builder, F)
            others = other_enhancers(factors, builder)
            if others and usual and RATING_ORDER.get(v["K"], 99) < RATING_ORDER[usual]:
                chk["K"] = (f"시공사 평소 등급({usual})보다 높음: 시공사 외 신용보강 반영 가능"
                            f"({', '.join(others)})")
        v["L"] = None
        # M·N
        rr = rate_range(trades)
        v["M"] = round(rr.low / 100, 6) if rr.low is not None else "-"   # 거래 없음은 '-'(사용자 2026-11-19)
        v["N"] = round(rr.high / 100, 6) if rr.high is not None else "-"
        notes = [n for n in rr.notes if not n.startswith("거래 없음")] + notes
        # O·P
        # 앞 줄 값이 비었거나 비정상적으로 길면(문서 본문이 섞인 값) 이어받지 않고 문서에서 다시 찾는다.
        # 앞 줄 신용보강의 시공사 이름이 한두 글자 틀린 장부 오타면 고쳐서 쓰고, 판단이 안 되면 문서에서 다시 찾는다.
        prior_p = None
        if (same_builder and prior.values.get("O") and prior.values.get("P")
                and len(prior.values["P"]) <= 150 and len(prior.values["O"]) <= 200):
            prior_p = self.checked_credit(prior.values["P"], builder)
        if prior_p:
            # 장부 문장이 평가 문서 문장과 한두 글자만 다르면 장부 오타로 보고 문서 문장으로 바꾼다
            # (2026-11-24 뉴스타더그리드제일차: 장부 '작므보충' -> 문서 '자금보충')
            docs_all = [d for r in S for d in (r["match"], r["latest"]) if d]
            for f in (x for d in docs_all for x in d.get("factors", [])):
                f = re.split(r"\s\d{1,2}\s", ju(f))[0].strip()
                # 글자 수가 같은 것만(글자가 바뀐 오타). '연대보증' vs '연대보증 의무' 같은 장부 표현 차이는 그대로 둔다
                if (len(bare(f)) == len(bare(prior_p)) >= 10
                        and 0 < _edit_distance(bare(f), bare(prior_p)) <= 2):
                    prior_p = f
                    break
            v["O"], v["P"] = prior.values["O"], prior_p
        else:
            v["O"] = site_text(S, v["D"])
            # 신용보강 문장: 한신평 -> 한기평 -> NICE 순(장부 문체와 가까운 순)
            pref = [ev["kis"], ev["kr"], ev["nice"]]
            pf = [f for r in pref for d in (r["match"] or r["latest"],) if d for f in d.get("factors", [])]
            v["P"] = credit_text(pf + factors, builder)
            if not v["O"]:
                chk["O"] = "사업지를 찾지 못함"
        if v.get("O"):   # 문서에서 온 겹친 공백 정리(2026-11-26 아델라제십차 '규모의  오피스텔')
            v["O"] = re.sub(r"\s+", " ", v["O"]).strip()
        if reason.startswith("평가사 문서 없음"):
            # 이번 평가 문서가 없어 SPC 표(장부)의 옛 시공사로 채운 줄: 그사이 신용공여자가 바뀌었을 수 있다
            chk["J"] = "이번 평가 문서가 없어 예전 시공사로 채움(신용공여자 변경 여부 확인)"
        if verdict == "확인 필요":
            failed = any("조회 실패" in e for e in ev["errors"])
            why = ("평가사 사이트 조회 실패로 판정 못 함(다음 실행 때 자동으로 다시 조회)" if failed else
                   "NICE·한신평에 이번 발행의 평가 문서가 없음(한기평·서울신용평가만 평가했거나 아직 공시 전일 수 있음)")
            chk["J"] = why
            notes.insert(0, why)
        # 평가사 조회 실패는 판정을 못 했거나 회차를 못 찾았을 때만 비고에 남긴다(그때만 다시 조회할 가치가 있다)
        if ev["errors"] and (verdict == "확인 필요" or not v.get("C")):
            notes += list(dict.fromkeys(ev["errors"]))
        v["Q"] = "; ".join(notes) or None
        # R: 차주(시행사). 장부(A~Q) 밖 참고 칸이라 노란 표시는 하지 않는다(2026-12-15)
        v["R"] = next((d.get("borrower") for d in [r["match"] for r in S] + [r["latest"] for r in S]
                       if d and d.get("borrower")), None)
        return o


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def asset_type(docs) -> str | None:
    for d in docs:
        t = (d.get("type") or "").replace(" ", "")
        if not t:
            continue
        if "PF" in t or "ProjectFinance" in t:
            return "PF Loan"
        if t.startswith("대출채권"):
            return "대출채권 유동화"
        if t.startswith("CDO"):
            return "CDO 유동화"
        return re.sub(r"\(.*?\)", "", d["type"]).strip()
    return None


def _judge_docs(S: list[dict]) -> list[dict]:
    """판정에 쓸 문서: 회차가 맞는 문서들. 없으면 평가사들 중 '가장 최근' 문서 하나만.
    (옛 문서의 신용공여자가 지금과 다를 수 있다: 2026-03 포스코이앤씨 -> 2026-09 건설공제조합 사례)"""
    docs = [r["match"] for r in S if r["match"]]
    if not docs:
        latest = [r["latest"] for r in S if r["latest"]]
        docs = sorted(latest, key=lambda d: d["doc_date"], reverse=True)[:1]
    return docs


def site_text(S: list[dict], d_value: str | None) -> str | None:
    for d in [x for r in S for x in (r["match"], r["latest"])]:
        if d and d.get("site"):
            return d["site"]
    if d_value and d_value != "PF Loan":
        return d_value   # 사업지가 없는 유형은 형태만(사용자 결정)
    return None


def credit_text(factors: list[str], builder: str | None) -> str | None:
    """등급 근거 중 시공사가 나오는 문장(한신평 먼저 - 장부 표현과 가깝다). 각주 번호 등 꼬리를 자른다."""
    for f in factors:
        if builder and bare(builder) in bare(f):
            f = re.split(r"\s\d{1,2}\s", ju(f))[0].strip()
            return f
    return ju(factors[0]) if factors else None
