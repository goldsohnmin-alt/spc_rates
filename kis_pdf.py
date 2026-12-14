"""한신평 Rating Summary PDF 1~3쪽에서 판정·채움에 필요한 부분을 뽑는다.

- 주요 평가요소: 등급의 근거가 된 의무(예: '롯데건설(주)의 SPC에 대한 자금보충 및 미이행시 기초자산 채무인수').
  여기에 시공사가 나오면 시공사 신용공여 건이다.
- 평가 개요 표: 회차·신용등급·발행금액·발행일·만기일(한 PDF에 여러 회차가 있을 수 있다).
  아래쪽 '신용등급 기부여 내역' 표(지난 회차)는 읽지 않는다.
- 주관회사(I), 유동화 유형(D), 사업 개요 표(사업명·사업부지) 또는 '본 사업은 ... 일원에 ...을 개발하는' 문장(O).
"""
from __future__ import annotations

import re

import pdfplumber

# 등급: A1~A3 외에 B+·C 등도 있다(2026-11-12 뉴스타트디엠 B+ (sf)). 취소는 WR.
RATING = r"(?:[A-D][123]?[+-]?\s*\(sf\)|WR)"
# 회차 표. 정기평가는 '직전등급 현재등급' 두 칸이 있다(노원제일차 2026-08-18) -> 뒤의 현재등급을 쓴다.
SERIES_RE = re.compile(
    rf"(ABSTB|ABCP|전자단기사채|기업어음)\s+제\s*([\d-]+)\s*회(?:차)?\s+({RATING})\s+(?:({RATING})\s+)?"
    r"(\d[\d,]*(?:\.\d+)?)\s*억원\s+(\d{4}\.\d{2}\.\d{2})\s+(\d{4}\.\d{2}\.\d{2})")


def _rating(s: str) -> str:
    return re.sub(r"\s*\(sf\)", "", s).strip()


def read_text(path: str, pages: int = 3) -> str:
    """줄 끝 공백을 남겨서 읽는다(줄 끝 공백이 있으면 원래 띄어쓰기, 없으면 단어 중간 줄바꿈)."""
    with pdfplumber.open(path) as p:
        return "\n".join((pg.extract_text(keep_blank_chars=True) or "") for pg in p.pages[:pages])


def join_lines(s: str) -> str:
    """줄을 이어 한 문장으로: 줄 끝에 공백이 있었으면 띄우고, 없으면 붙인다."""
    s = re.sub(r"[ \t]+\n\s*", " ", s)
    s = re.sub(r"\n\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _site(text: str) -> tuple[str | None, str | None]:
    """(사업지 문장, 출처) - '사업 개요' 표 -> '본 사업은 ...' 문장 -> '○○도 소재 ...사업' 순서."""
    m = re.search(r"사업\s*개요\s*\n(.*?)(?:\n시행|\n시공사|\n[^\n]*?(?:기초자산|차주|한편))", text, re.S)
    if m:
        f = {k: v.strip() for k, v in re.findall(r"^(사업명|사업내용|사업부지|사업지|위치)\s+(.+)$", m.group(1), re.M)}
        # 주소 칸 이름이 문서마다 다르다: 사업부지 / 사업지 / 위치(모니모용산제이차 2026-11-04)
        site = f.get("사업부지") or f.get("사업지") or f.get("위치")
        if site and f.get("사업명"):
            words = f["사업명"].split()
            # 사업명 앞쪽의 지명이 사업부지에 이미 있으면 뺀다('하남 미사 오피스텔' -> '미사 오피스텔')
            while len(words) > 2 and words[0] in site:
                words.pop(0)
            return f"{site} {' '.join(words)}", "표"
    flat = join_lines(text)
    m = re.search(r"본\s*(?:건\s*)?사업은\s*(?:차주가\s*)?(.+?일원)\s*(?:의\s*부지)?(?:에서|에)\s*(.{2,80}?)(?:을|를)\s*"
                  r"(개발|조성|신축|건축|재건축)(?:하여\s*공급)?하는", flat)
    if m:
        what = re.sub(r"\(이하[^)]*\)", "", m.group(2))
        what = re.sub(r"\s*등$", "", what.strip())
        return f"{m.group(1)} {what} 등 {m.group(3)}사업", "문장"
    # 옛 서식(2020~2022): '본 사업은 (차주가) 경기도 … 일원의 부지에 / 1,234㎡의 대지에 / …블럭에 WHAT을 신축하여 분양하는 것'
    # (2026-12-14: 과거채우기 2020~2021년 '사업지를 찾지 못함' 361칸, 표본 250건 중 38 -> 95건)
    m = re.search(r"본\s*(?:건\s*)?사업은\s*(?:차주가\s*)?((?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|충북|충남"
                  r"|전라|전북|전남|경상|경북|경남|제주)[^.]{2,120}?)(?:에서|에)\s+([^.]{2,80}?)(?:을|를)\s*"
                  r"(신축|개발|건축|조성|재건축)", flat)
    if m:
        area = r"\s*(?:의\s*)?(?:전체\s*)?(?:면적\s*)?[\d,.]+\s*(?:㎡|m2)\s*(?:규모의?)?\s*"
        a = re.sub(r"\(이하[^)]*\)", "", m.group(1))
        a = re.sub(area, " ", a)
        a = re.sub(r"\s*(?:의\s*)?(?:사업부지|공원시설부지|부지|대지|토지)$", "", a.strip())
        what = re.sub(r"\s*등$", "", re.sub(area, " ", re.sub(r"\(이하[^)]*\)", "", m.group(2))).strip())
        return f"{a.strip()} {what} 등 {m.group(3)}사업", "옛 문장"
    # '본 사업은 서울시 금천구 가산동 60-26에 시행되는 가산동 현대 지식산업센터 사업으로'
    m = re.search(r"본\s*(?:건\s*)?사업은\s*(?:차주가\s*)?([가-힣]+(?:특별시|광역시|시|도)\s[^.]{2,80}?)\s*에\s*"
                  r"(?:시행|진행|추진)되는\s*([^.]{2,60}?)\s*사업", flat)
    if m:
        return f"{m.group(1).strip()} {m.group(2).strip()} 사업", "옛 문장"
    # 주소 없이 지역만 적힌 문서(엠에프처인제일차: '경기도 소재에서 진행되는 개발사업')
    m = re.search(r"([가-힣]+(?:특별시|광역시|특별자치시|특별자치도|도|시|군|구))\s*소재(?:에서|의)?\s*"
                  r"(?:진행되는\s*|위치한\s*)?([가-힣 ]{0,20}?사업)", flat)
    if m:
        return f"{m.group(1)} 소재 {m.group(2).strip()}", "지역"
    return None, None


# 옛 서식(대략 2025년 초 이전): '주요 평가요소' 제목 없이 평가 의견 문단이
# '다음 요인을 고려하여 … 부여한다.' / '다음의 사항을 고려하여 … 유지한다.' / '주요 고려사항은 다음과 같다.'로 끝나고,
# 그 아래 근거가 글머리표 줄로 온다. 글머리표 글자는 PDF에서 빠져 줄 앞 공백만 남는다(2023-01-10 티에스화이트).
# 근거가 길면 다음 줄로 이어지는데, 이어지는 줄은 앞 공백 없이 시작한다(2022-09-20 에스지씨이테크건설).
# '아래의 사항을 고려하여'(2024-02-20 뉴스타촉진), 글머리표 없는 '주요평가요소 … 주요 평가 요소는 다음과 같다.'(2024-06-12 와이비남천)도 있다.
# 낱말 중간에 줄바꿈이 끼기도 한다('다\n음의 사항', '아\n래의'). '요소를'(2023-08-17 제이부르크제오차)도 있다.
OLD_INTRO = re.compile(r"(?:(?:다\s*음|아\s*래)\s*(?:의\s*)?(?:요\s*인|사\s*항|요\s*소)\s*(?:을|를)\s*고\s*려\s*하\s*여"
                       r"|다\s*음\s*과\s*같)[^.]*?다\s*\.")
BULLET_CH = "•⚫●▪■◦○-"   # \uf0xx: 글꼴 전용 글머리표(2019-07-12 엠에스위례제일차)


def _old_factors(text: str, end: str) -> list[str]:
    # 등급 문장('…의 신용등급을 … 고려하여 … 부여한다.') 바로 뒤가 근거 목록이다. 앞 400자 안에 '등급'이 있는 것만 쓴다.
    intro = next((i for i in OLD_INTRO.finditer(text)
                  if re.search(r"등\s*급", text[max(0, i.start() - 400):i.end()])), None)
    if not intro:
        return []
    body = re.split(end, text[intro.end():], maxsplit=1)[0]
    items, cur, prev_blank = [], None, True
    for line in body.split("\n"):
        if not line.strip():
            if cur:
                items.append(cur)
                cur = None
            prev_blank = True
            continue
        starts_item = line[:1].isspace() or line.lstrip()[:1] in BULLET_CH
        if starts_item:
            if cur:
                items.append(cur)
            cur = line.lstrip().lstrip(BULLET_CH).lstrip() + "\n"   # 줄 끝 공백은 그대로(join_lines 띄어쓰기 판단)
        elif cur is not None and not prev_blank:
            cur += line + "\n"
        else:
            break          # 글머리표 뒤 빈 줄 다음에 들여쓰기 없는 새 문단 -> 근거 끝
        prev_blank = False
    if cur:
        items.append(cur)
    out = [re.split(r"\s\d{1,2}(?:\s|$)", join_lines(b))[0].strip() for b in items]
    return [f for f in out if len(f) >= 6]


def parse(text: str) -> dict:
    out = {}
    head = re.split(r"신용등급\s*기부여\s*내역|주요\s*평가요소", text)[0]
    out["series"] = [dict(kind={"전자단기사채": "ABSTB", "기업어음": "ABCP"}.get(m.group(1), m.group(1)),
                          series=m.group(2), rating=_rating(m.group(4) or m.group(3)), amount=_num(m.group(5)),
                          issue=m.group(6).replace(".", "-"), maturity=m.group(7).replace(".", "-"))
                     for m in SERIES_RE.finditer(head) if _rating(m.group(4) or m.group(3)) != "WR"]
    # 주요 평가요소 글머리표가 끝나는 곳: 유동화 개요 / 위험요인 / (수시·정기평가 문서) '수시평가 사유'·'평가 사유'
    # (2026-11-04 모니모용산제이차 수시평가: 마지막 근거 뒤에 '수시평가 사유' 본문이 통째로 붙었던 문제)
    # 제목 글자 사이에 줄바꿈이 끼기도 한다(2026-11-24 이마치브라더스제사차: '유'와 '동화 개요'가 다른 줄) -> 글자마다 공백 허용
    sp = lambda w: r"\s*".join(w)
    end = rf"{sp('유동화개요')}|{sp('위험요인')}|(?:수시|정기)?{sp('평가사유')}"
    m = re.search(rf"주요\s*평가요소(.*?)(?:{end})", text, re.S)
    if m:
        bullets = re.split(r"•\s*", m.group(1))[1:]
        # 각주 번호와 그 뒤 쪽머리(예: '... 채무인수 1 하이드인덕평제일차(주)')를 자른다
        out["factors"] = [re.split(r"\s\d{1,2}(?:\s|$)", join_lines(b))[0].strip() for b in bullets if b.strip()]
    if not out.get("factors"):
        f = _old_factors(text, end)
        if f:
            out["factors"] = f
    m = re.search(r"주관회사\s+(\S+)", text)
    if m:
        out["arranger"] = m.group(1)
    m = re.search(r"유동화\s*유형\s+([^\n]+)", text)
    if m:
        out["type"] = m.group(1).strip()
    out["site"], out["site_from"] = _site(text)
    return out
