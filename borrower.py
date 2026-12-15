"""평가 문서 본문에서 차주(시행사) 이름을 찾는다(2026-12-15).

장부(A~Q)에는 넣지 않고, 사이트의 R '차주' 칸과 PF 사업장 맞춤(analysis/pf_map)에만 쓴다.
예) 한신평 '차주 마스턴제116호강남프리미어프로젝트금융투자(주) 대출약정금 …'
    NICE  '(차주 : 스타리버㈜) 본건 사업 …'
    한기평 '차주 에이치앤엘어드밴스드(주) 유동화자산 …'
    본문  '케이시티㈜(이하 "차주")에게 대출을 실행하고 …'
2단계 SPC 구조의 '차주SPC'는 실제 시행사가 아니므로 이름 뒤에 '(차주SPC)'를 붙인다.
"""
from __future__ import annotations
import re

CORP = r"(?:㈜|\(주\)|\(유\)|주식회사|유한회사)"
WORD = r"[가-힣A-Za-z0-9&·\-]"
# 회사 표시가 앞이나 뒤에 붙은 이름. 프로젝트금융투자·PFV 는 표시가 없어도 회사로 본다
NAME = (rf"(?:{CORP}\s?{WORD}{{2,40}}|{WORD}{{2,40}}?(?:{CORP}|프로젝트금융투자{CORP}?|PFV|피에프브이{CORP}?))")

_LABEL = re.compile(rf"차\s?주\s*(SPC)?\s*[:：]?\s*\(?\s*({NAME})")
_AKA = re.compile(rf"({NAME})\s*\(\s*이하\s*[“\"'‘]?\s*차\s?주")
_NOT = ("본건", "대출", "자금", "유동화", "당사", "신탁")


def _clean(s: str) -> str:
    s = re.sub(r"\s+", "", s)
    return s.replace("(주)", "㈜").replace("주식회사", "㈜") if s.count("㈜") + s.count("(주)") <= 1 else s


def find(text: str) -> str | None:
    if not text:
        return None
    flat = re.sub(r"\s+", " ", text)
    for m in _AKA.finditer(flat):
        name = m.group(1)
        if not any(name.startswith(w) for w in _NOT):
            return _clean(name) + (" (차주SPC)" if _spc(name) else "")
    for m in _LABEL.finditer(flat):
        name = m.group(2)
        if any(name.startswith(w) for w in _NOT):
            continue
        return _clean(name) + (" (차주SPC)" if m.group(1) or _spc(name) else "")
    return None


def _spc(name: str) -> bool:
    """'네이처스제일차㈜'처럼 유동화회사 이름이면 실제 시행사가 아니다."""
    return bool(re.search(r"제[일이삼사오육칠팔구십백\d]+차", name))
