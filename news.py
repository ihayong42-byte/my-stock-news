# -*- coding: utf-8 -*-
"""내 종목 뉴스

종목 목록에 적힌 종목들의 최근 뉴스 제목과 링크를 Google 뉴스에서 모아
보기 좋은 홈페이지(HTML) 한 장으로 만듭니다. 두 곳에서 돌아갑니다.

1) 내 노트북 (윈도우 작업 스케줄러, 매일 07:30)
   - 최신 페이지:   주식/내종목뉴스.html
   - 날짜별 보관:   주식/뉴스기록/YYYY-MM-DD.html
   - 원본 데이터:   주식/뉴스자동화/data/YYYY-MM-DD.json
   - 노트북이 꺼져 있던 날의 페이지는 인터넷 홈페이지에서 받아와 채웁니다.

2) GitHub 서버 (매일 06:41 무렵, 노트북이 꺼져 있어도 실행)
   - 저장소: https://github.com/ihayong42-byte/my-stock-news
   - 홈페이지: https://ihayong42-byte.github.io/my-stock-news/
   - python news.py --site 폴더
   - 종목 목록은 비공개 설정(STOCKS_LIST)에서 읽고,
     페이지는 비밀번호(PAGE_PASSWORD)로 잠가서 올립니다. 비밀번호가 없으면 올리지 않습니다.

직접 실행:  python news.py          (만들기만)
            python news.py --open   (만들고 바로 열기)
            python news.py --check  (종목별 상위 기사 제목만 화면에 출력)
"""

import base64
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

KST = timezone(timedelta(hours=9))
APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
STOCKS_FILE = APP_DIR / "종목목록.txt"
ENV_FILE = APP_DIR / ".env"
SYNC_MARK = APP_DIR / ".stocks_synced"
DATA_DIR = APP_DIR / "data"
LOG_FILE = APP_DIR / "실행기록.txt"
MAIN_NAME = "내종목뉴스.html"
MAIN_PAGE = ROOT / MAIN_NAME
ARCHIVE_NAME = "뉴스기록"
ARCHIVE_DIR = ROOT / ARCHIVE_NAME
ICON_DIR = APP_DIR / "icons"
ICON_FILES = ("apple-touch-icon.png", "icon-192.png", "icon-512.png")

FEATURED = 4          # 위에서부터 크게 보여줄 종목 수
KO_MAX_BIG = 6        # 큰 칸에 보여줄 한국어 기사 수
KO_MAX_SMALL = 4      # 작은 칸에 보여줄 한국어 기사 수
EN_MAX = 3            # 해외(영문) 기사 수
ARCHIVE_DAYS = 30     # 아래쪽 '지난 뉴스'에 보여줄 날짜 수
WEEKDAYS = "월화수목금토일"
# 기사가 아닌 시세 안내 페이지는 뺍니다.
SKIP = re.compile(r"Stock Price|Quote & History|Stock Quote|Price Today|Earnings Calendar|주가 및 뉴스|시세 및 차트", re.I)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

# 비밀번호 잠금 설정 (브라우저 쪽 코드와 같아야 합니다)
SALT = b"my-stock-news/v1"
ITERATIONS = 310000

PUBLIC_LOG = False    # 서버(공개 기록)에서 돌 때는 기록에 종목 이름을 남기지 않습니다.


# ---------------------------------------------------------------- 기록

def log(msg):
    line = f"[{datetime.now(KST):%Y-%m-%d %H:%M:%S}] {msg}"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if sys.stdout:
        try:
            print(line)
        except Exception:
            pass


def trim_log(max_lines=2000):
    try:
        lines = LOG_FILE.read_text(encoding="utf-8").splitlines()
        if len(lines) > max_lines:
            LOG_FILE.write_text("\n".join(lines[-max_lines:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def read_env():
    """뉴스자동화/.env 파일의 설정값(비밀번호, 홈페이지 주소 등)을 읽습니다."""
    env = {}
    try:
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    for k in ("PAGE_PASSWORD", "SITE_URL", "GITHUB_REPO"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


# ---------------------------------------------------------------- 종목 목록

def load_stocks():
    text = os.environ.get("STOCKS_LIST") or STOCKS_FILE.read_text(encoding="utf-8-sig")
    stocks = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")] + ["", "", "", ""]
        name, desc, q_ko, q_en = parts[:4]
        if not name:
            continue
        stocks.append({
            "id": f"s{len(stocks) + 1}",
            "name": name,
            "desc": desc,
            "q_ko": q_ko or name,
            "q_en": q_en,
        })
    return stocks


# ---------------------------------------------------------------- 뉴스 가져오기

def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def build_query(query, days):
    q = f"({query})" if " OR " in query else query
    return f"{q} when:{days}d"


def search_url(query, lang):
    params = "hl=ko&gl=KR&ceid=KR:ko" if lang == "ko" else "hl=en-US&gl=US&ceid=US:en"
    return "https://news.google.com/search?q=" + urllib.parse.quote(query) + "&" + params


def fetch(query, lang, days):
    params = "hl=ko&gl=KR&ceid=KR:ko" if lang == "ko" else "hl=en-US&gl=US&ceid=US:en"
    url = ("https://news.google.com/rss/search?q="
           + urllib.parse.quote(build_query(query, days)) + "&" + params)
    last_error = None
    for attempt in range(3):
        try:
            root = ET.fromstring(http_get(url))
            break
        except Exception as e:  # 인터넷 끊김 등: 잠깐 쉬고 다시 시도
            last_error = e
            time.sleep(3 * (attempt + 1))
    else:
        raise last_error

    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        source = (src.text or "").strip() if src is not None else ""
        if source and title.endswith(" - " + source):
            title = title[: -(len(source) + 3)].strip()
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate")).astimezone(KST).isoformat()
        except Exception:
            pub = ""
        if not title or not link.startswith("https://") or SKIP.search(title):
            continue
        items.append({"title": title, "link": link, "source": source, "pub": pub, "lang": lang})
    return items


def norm(title):
    return re.sub(r"[\W_]+", "", title.lower())[:40]


def words(title):
    return {w for w in re.findall(r"\w+", title.lower()) if len(w) > 1}


def similar(a, b):
    """제목 단어가 60% 이상 겹치면 같은 기사로 봅니다."""
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= 0.6


def clean(items, limit=12):
    """최신순 정렬 + 같은 기사(제목이 거의 같은 기사) 중복 제거"""
    seen_keys, seen_words, out = set(), [], []
    for it in sorted(items, key=lambda x: x["pub"], reverse=True):
        key, ws = norm(it["title"]), words(it["title"])
        if key in seen_keys or any(similar(ws, w) for w in seen_words):
            continue
        seen_keys.add(key)
        seen_words.append(ws)
        out.append(it)
        if len(out) >= limit:
            break
    return out


def collect(stock):
    recent = fetch(stock["q_ko"], "ko", 2)
    ko = clean(recent)
    if len(ko) < 3:  # 이틀 사이 기사가 적으면 일주일로 넓힘
        ko = clean(recent + fetch(stock["q_ko"], "ko", 7))
    en = []
    if stock["q_en"]:
        en = clean(fetch(stock["q_en"], "en", 3), EN_MAX)
        if not en:
            en = clean(fetch(stock["q_en"], "en", 7), EN_MAX)
    return ko, en


# ---------------------------------------------------------------- 홈페이지 만들기

def esc(s):
    return html.escape(s or "", quote=True)


def ago(iso, now):
    if not iso:
        return ""
    minutes = int((now - datetime.fromisoformat(iso)).total_seconds() // 60)
    if minutes < 1:
        return "방금 전"
    if minutes < 60:
        return f"{minutes}분 전"
    if minutes < 60 * 24:
        return f"{minutes // 60}시간 전"
    return f"{minutes // (60 * 24)}일 전"


def full_time(iso):
    if not iso:
        return ""
    d = datetime.fromisoformat(iso)
    return f"{d.month}월 {d.day}일 {d:%H:%M}"


def kdate(d):
    return f"{d.year}년 {d.month}월 {d.day}일 {WEEKDAYS[d.weekday()]}요일"


def ktime(d):
    ampm = "오전" if d.hour < 12 else "오후"
    h = d.hour % 12 or 12
    return f"{ampm} {h}:{d.minute:02d}"


def short_name(name):
    return name if len(name) <= 8 else name.split()[0]


def news_list(items, now, cls="news"):
    if not items:
        return ""
    rows = []
    for it in items:
        badge = '<span class="badge">EN</span>' if it["lang"] == "en" else ""
        meta = " · ".join(x for x in (esc(it["source"]), ago(it["pub"], now)) if x)
        rows.append(
            f'<li><a href="{esc(it["link"])}" target="_blank" rel="noopener noreferrer" '
            f'title="{esc(full_time(it["pub"]))}">'
            f'<span class="t">{badge}{esc(it["title"])}</span>'
            f'<span class="m">{meta}</span></a></li>'
        )
    return f'<ul class="{cls}">' + "".join(rows) + "</ul>"


def stock_tile(s, now, big):
    ko = s["ko"][: KO_MAX_BIG if big else KO_MAX_SMALL]
    en = s["en"][:EN_MAX]
    count = len(ko) + len(en)
    if not s["ok"]:
        eyebrow = '<p class="eyebrow muted">뉴스를 불러오지 못했습니다</p>'
    elif count:
        eyebrow = f'<p class="eyebrow">새 소식 {count}건</p>'
    else:
        eyebrow = '<p class="eyebrow muted">최근 일주일 새 소식 없음</p>'
    ctas = [f'<a class="btn" href="{esc(search_url(s["q_ko"], "ko"))}" target="_blank" rel="noopener noreferrer">뉴스 더 보기</a>']
    if s["q_en"]:
        ctas.append(f'<a class="btn secondary" href="{esc(search_url(s["q_en"], "en"))}" target="_blank" rel="noopener noreferrer">해외 뉴스</a>')
    body = news_list(ko, now)
    if en:
        body += '<p class="list-label">해외 기사</p>' + news_list(en, now)
    if not ko and not en and s["ok"]:
        body = '<p class="empty">최근 일주일 동안 이 종목의 새 기사가 없습니다.</p>'
    return (
        f'<section class="tile {"big" if big else "small"}" id="{s["id"]}">'
        f'{eyebrow}<h2>{esc(s["name"])}</h2><p class="sub">{esc(s["desc"])}</p>'
        f'<div class="ctas">{"".join(ctas)}</div>{body}</section>'
    )


def digest_tile(results, now):
    rows, used = [], set()
    for s in results:
        # 다른 종목 줄에 이미 나온 기사는 건너뛰고 그다음 기사를 고릅니다.
        candidates = s["ko"] + s["en"]
        first = next((it for it in candidates if norm(it["title"]) not in used),
                     candidates[0] if candidates else None)
        if first:
            used.add(norm(first["title"]))
            badge = '<span class="badge">EN</span>' if first["lang"] == "en" else ""
            rows.append(
                f'<li><a href="{esc(first["link"])}" target="_blank" rel="noopener noreferrer">'
                f'<span class="n">{esc(s["name"])}</span>'
                f'<span class="t">{badge}{esc(first["title"])}'
                f'<span class="m">{esc(first["source"])} · {ago(first["pub"], now)}</span></span></a></li>'
            )
        else:
            rows.append(
                f'<li><a href="#{s["id"]}"><span class="n">{esc(s["name"])}</span>'
                f'<span class="t dim">새 소식 없음</span></a></li>'
            )
    return (
        '<section class="tile dark" id="digest">'
        '<p class="eyebrow">한눈에 보기</p><h2>종목별 최신 헤드라인.</h2>'
        '<p class="sub">종목마다 가장 최근 기사 하나씩.</p>'
        f'<ul class="digest">{"".join(rows)}</ul></section>'
    )


CSS = """
:root{--text:#1d1d1f;--muted:#6e6e73;--tile:#f5f5f7;--line:#d2d2d7;--blue:#0071e3;--link:#0066cc;--orange:#b64400}
*{box-sizing:border-box;margin:0;padding:0}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{font-family:"SF Pro KR","SF Pro Text",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard Variable",Pretendard,"Malgun Gothic",sans-serif;
  color:var(--text);background:#fff;font-size:17px;line-height:1.47;letter-spacing:-.01em;word-break:keep-all;-webkit-font-smoothing:antialiased}
a{color:inherit}
.nav{position:sticky;top:0;z-index:10;height:44px;background:rgba(255,255,255,.8);
  -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid rgba(0,0,0,.08)}
.nav-inner{max-width:1024px;height:100%;margin:0 auto;padding:0 22px;display:flex;align-items:center;gap:22px}
.brand{font-size:14px;font-weight:600;white-space:nowrap;text-decoration:none;display:flex;align-items:center;gap:7px}
.brand i{width:8px;height:8px;border-radius:50%;background:var(--blue);display:inline-block}
.nav-links{flex:1;display:flex;gap:22px;overflow-x:auto;scrollbar-width:none;
  -webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 32px),transparent);mask-image:linear-gradient(90deg,#000 calc(100% - 32px),transparent)}
.nav-links::-webkit-scrollbar{display:none}
.nav-links a{font-size:12px;color:rgba(0,0,0,.8);text-decoration:none;white-space:nowrap;padding:12px 0}
.nav-links a:hover{color:#000}
.hero{text-align:center;padding:84px 22px 72px}
.hero .date{font-size:17px;font-weight:600;color:var(--muted)}
.hero h1{font-size:56px;line-height:1.07;font-weight:600;letter-spacing:-.015em;margin-top:8px}
.hero .sub{font-size:24px;line-height:1.3;margin-top:12px}
.hero .note{font-size:14px;color:var(--muted);margin-top:18px}
.ctas{display:flex;gap:14px;justify-content:center;flex-wrap:wrap;margin-top:22px}
.btn{display:inline-block;padding:11px 21px;border-radius:980px;border:1px solid var(--blue);background:var(--blue);color:#fff;
  font-size:17px;line-height:1.18;text-decoration:none;transition:background .2s,color .2s}
.btn:hover{background:#0077ed;border-color:#0077ed}
.btn.secondary{background:transparent;color:var(--link)}
.btn.secondary:hover{background:var(--blue);color:#fff}
.tiles{padding:0 12px;display:grid;gap:12px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.grid .tile:last-child:nth-child(odd){grid-column:1/-1}
.tile{background:var(--tile);text-align:center;padding:60px 48px 56px;scroll-margin-top:44px}
.tile.dark{background:#000;color:#f5f5f7}
.tile h2{font-size:48px;line-height:1.08;font-weight:600;letter-spacing:-.01em}
.tile .sub{font-size:24px;line-height:1.3;margin-top:6px}
.tile.small{padding:52px 32px 48px}
.tile.small h2{font-size:32px;line-height:1.13}
.tile.small .sub{font-size:19px}
.eyebrow{font-size:14px;font-weight:600;color:var(--orange);margin-bottom:6px}
.eyebrow.muted{color:var(--muted)}
.tile.dark .eyebrow{color:#f5f5f7;opacity:.7}
.news{list-style:none;max-width:720px;margin:36px auto 0;text-align:left;border-bottom:1px solid var(--line)}
.news li{border-top:1px solid var(--line)}
.news a{display:block;padding:15px 2px;text-decoration:none}
.news .t{display:block;font-size:17px;font-weight:600;line-height:1.38}
.news .m{display:block;font-size:12px;color:var(--muted);margin-top:4px;font-weight:400}
.news a:hover .t{color:var(--link);text-decoration:underline}
.tile.small .news{margin-top:28px}
.tile.small .news .t{font-size:15px}
.list-label{max-width:720px;margin:28px auto 0;text-align:left;font-size:12px;font-weight:600;color:var(--muted)}
.list-label + .news{margin-top:8px}
.badge{display:inline-block;font-size:10px;font-weight:600;line-height:1;padding:3px 5px;border-radius:4px;margin-right:6px;
  vertical-align:2px;border:1px solid currentColor;opacity:.6}
.empty{margin-top:32px;color:var(--muted);font-size:15px}
.digest{list-style:none;max-width:860px;margin:40px auto 0;text-align:left;border-bottom:1px solid #424245}
.digest li{border-top:1px solid #424245}
.digest a{display:flex;gap:24px;padding:14px 2px;text-decoration:none}
.digest .n{flex:0 0 190px;font-size:14px;color:#86868b;padding-top:2px}
.digest .t{flex:1;font-size:17px;font-weight:600;line-height:1.38}
.digest .t.dim{color:#86868b;font-weight:400}
.digest .m{display:block;font-size:12px;color:#86868b;font-weight:400;margin-top:3px}
.digest a:hover .t{color:#2997ff}
footer{background:var(--tile);margin-top:12px;color:rgba(0,0,0,.56);font-size:12px;line-height:1.33}
.foot{max-width:980px;margin:0 auto;padding:22px 22px 44px}
.foot h3{font-size:12px;font-weight:600;color:var(--text);margin-bottom:10px}
.archive{display:flex;flex-wrap:wrap;gap:8px 22px;padding-bottom:18px;border-bottom:1px solid var(--line)}
.archive a{color:#424245;text-decoration:none}
.archive a:hover{text-decoration:underline}
.archive .cur{color:var(--text);font-weight:600}
.foot p{margin-top:12px}
@media (max-width:734px){
  .nav-inner{padding:0 16px;gap:16px}
  .hero{padding:56px 20px 48px}
  .hero h1{font-size:40px}
  .hero .sub{font-size:19px}
  .tiles{padding:0}
  .grid{grid-template-columns:1fr}
  .tile,.tile.small{padding:48px 20px 44px}
  .tile h2{font-size:32px}
  .tile .sub{font-size:19px}
  .news .t{font-size:16px}
  .digest a{flex-direction:column;gap:2px}
  .digest .n{flex:none;font-size:12px}
}
"""


def head_icons(prefix):
    """휴대폰 홈 화면 아이콘과 이름 (인터넷 홈페이지용)"""
    return (
        f'<link rel="apple-touch-icon" href="{prefix}icons/apple-touch-icon.png">\n'
        f'<link rel="icon" type="image/png" sizes="192x192" href="{prefix}icons/icon-192.png">\n'
        f'<link rel="manifest" href="{prefix}manifest.webmanifest">\n'
        '<meta name="apple-mobile-web-app-title" content="내 종목 뉴스">\n'
        '<meta name="apple-mobile-web-app-capable" content="yes">\n'
        '<meta name="mobile-web-app-capable" content="yes">\n'
        '<meta name="theme-color" content="#ffffff">\n'
    )


MANIFEST = {
    "name": "내 종목 뉴스",
    "short_name": "내 종목 뉴스",
    "start_url": "./",
    "scope": "./",
    "display": "standalone",
    "background_color": "#ffffff",
    "theme_color": "#ffffff",
    "icons": [
        {"src": "icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}


def render(results, now, archive_dates, in_archive, main_name=MAIN_NAME, archive_name=ARCHIVE_NAME, head_extra=""):
    main_href = f"../{main_name}" if in_archive else main_name
    arch_prefix = "" if in_archive else f"{archive_name}/"
    total = sum(len(s["ko"][: KO_MAX_BIG if i < FEATURED else KO_MAX_SMALL]) + len(s["en"][:EN_MAX])
                for i, s in enumerate(results))
    nav = "".join(f'<a href="#{s["id"]}">{esc(short_name(s["name"]))}</a>' for s in results)
    big = "".join(stock_tile(s, now, True) for s in results[:FEATURED])
    small = "".join(stock_tile(s, now, False) for s in results[FEATURED:])
    today = now.strftime("%Y-%m-%d")
    arch_links = []
    for d in archive_dates[:ARCHIVE_DAYS]:
        dd = datetime.strptime(d, "%Y-%m-%d")
        label = f"{dd.month}월 {dd.day}일 ({WEEKDAYS[dd.weekday()]})"
        cls = ' class="cur"' if d == today else ""
        arch_links.append(f'<a{cls} href="{arch_prefix}{d}.html">{label}</a>')
    archive_html = "".join(arch_links) or "<span>아직 보관된 날짜가 없습니다.</span>"
    title_prefix = "" if not in_archive else f"{now.month}월 {now.day}일 · "
    back = f'<a class="btn secondary" href="{main_href}">최신 뉴스로</a>' if in_archive else \
        '<a class="btn secondary" href="#archive">지난 뉴스</a>'

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{title_prefix}내 종목 뉴스</title>
{head_extra}<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css">
<style>{CSS}</style>
</head>
<body>
<nav class="nav"><div class="nav-inner">
<a class="brand" href="{main_href}"><i></i>내 종목 뉴스</a>
<div class="nav-links"><a href="#digest">한눈에</a>{nav}<a href="#archive">지난 뉴스</a></div>
</div></nav>
<header class="hero">
<p class="date">{kdate(now)}</p>
<h1>오늘의 내 종목 소식.</h1>
<p class="sub">{len(results)}개 종목에서 기사 {total}건을 모았습니다.</p>
<div class="ctas"><a class="btn" href="#digest">한눈에 보기</a>{back}</div>
<p class="note">{ktime(now)} 업데이트 · 출처 Google 뉴스</p>
</header>
<main class="tiles">
{digest_tile(results, now)}
{big}
<div class="grid">{small}</div>
</main>
<footer id="archive"><div class="foot">
<h3>지난 뉴스</h3>
<div class="archive">{archive_html}</div>
<p>매일 아침 자동으로 모은 뉴스 제목과 링크입니다. 기사 내용은 제목을 눌러 각 언론사 사이트에서 확인하세요.</p>
<p>종목이나 검색어를 바꾸려면 뉴스자동화 폴더의 종목목록.txt 를 고치면 됩니다. 이 페이지는 정보 모음일 뿐 투자 권유가 아닙니다.</p>
</div></footer>
</body>
</html>
"""


# ---------------------------------------------------------------- 비밀번호 잠금

LOCK_PAGE = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>내 종목 뉴스</title>
__HEAD__<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"SF Pro KR","SF Pro Text",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",Pretendard,"Malgun Gothic",sans-serif;
  color:#1d1d1f;background:#f5f5f7;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;
  -webkit-font-smoothing:antialiased;word-break:keep-all}
main{width:100%;max-width:380px;text-align:center;visibility:hidden}
body.ready main{visibility:visible}
.dot{display:inline-block;width:12px;height:12px;border-radius:50%;background:#0071e3}
h1{font-size:40px;line-height:1.1;font-weight:600;letter-spacing:-.015em;margin-top:14px}
.sub{font-size:19px;color:#6e6e73;margin-top:10px}
form{margin-top:32px;display:flex;flex-direction:column;gap:12px}
input{height:56px;border:1px solid #d2d2d7;border-radius:12px;padding:0 18px;font-size:17px;font-family:inherit;background:#fff;color:#1d1d1f;outline:none}
input:focus{border-color:#0071e3;box-shadow:0 0 0 4px rgba(0,113,227,.18)}
button{height:50px;border:0;border-radius:980px;background:#0071e3;color:#fff;font-size:17px;font-family:inherit;cursor:pointer}
button:hover{background:#0077ed}
button:disabled{opacity:.6;cursor:default}
#err{min-height:20px;margin-top:14px;font-size:14px;color:#e30000}
.note{margin-top:24px;font-size:12px;color:#86868b}
</style>
</head>
<body>
<main>
<span class="dot"></span>
<h1>내 종목 뉴스</h1>
<p class="sub">비밀번호를 입력하면 열립니다.</p>
<form id="f">
<input type="text" name="username" value="my-stock-news" autocomplete="username" hidden>
<input id="pw" type="password" name="password" placeholder="비밀번호" autocomplete="current-password" autocapitalize="off" autocorrect="off" spellcheck="false" required>
<button id="go" type="submit">열기</button>
</form>
<p id="err"></p>
<p class="note">이 기기에서 한 번 열면 다음부터는 바로 열립니다.</p>
</main>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
(function () {
  var P = JSON.parse(document.getElementById("payload").textContent);
  var STORE = "my-stock-news-key";
  function b64d(s) { return Uint8Array.from(atob(s), function (c) { return c.charCodeAt(0); }); }
  function b64e(u) { var s = ""; for (var i = 0; i < u.length; i++) s += String.fromCharCode(u[i]); return btoa(s); }
  function show() { document.body.className = "ready"; try { document.getElementById("pw").focus(); } catch (e) {} }
  function unlock(raw) {
    return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["decrypt"]).then(function (k) {
      return crypto.subtle.decrypt({ name: "AES-GCM", iv: b64d(P.iv) }, k, b64d(P.data));
    }).then(function (buf) { return new TextDecoder().decode(buf); });
  }
  function derive(pw) {
    return crypto.subtle.importKey("raw", new TextEncoder().encode(pw), "PBKDF2", false, ["deriveBits"]).then(function (base) {
      return crypto.subtle.deriveBits({ name: "PBKDF2", salt: b64d(P.salt), iterations: P.iter, hash: "SHA-256" }, base, 256);
    }).then(function (bits) { return new Uint8Array(bits); });
  }
  function render(page) {
    // 잠금 화면을 다 읽어들인 뒤에 바꿔 써야 두 화면이 겹치지 않습니다.
    function go() { document.open(); document.write(page); document.close(); }
    if (document.readyState === "complete") { go(); } else { window.addEventListener("load", go); }
  }
  if (!window.crypto || !crypto.subtle) {
    show();
    document.getElementById("err").textContent = "이 화면에서는 열 수 없습니다. 사파리나 크롬으로 열어 주세요.";
    return;
  }
  var saved = null;
  try { saved = localStorage.getItem(STORE); } catch (e) {}
  if (saved) {
    unlock(b64d(saved)).then(render, function () { try { localStorage.removeItem(STORE); } catch (e) {} show(); });
  } else {
    show();
  }
  document.getElementById("f").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var btn = document.getElementById("go"), err = document.getElementById("err"), raw;
    btn.disabled = true; err.textContent = "";
    derive(document.getElementById("pw").value.trim()).then(function (r) { raw = r; return unlock(r); }).then(function (page) {
      try { localStorage.setItem(STORE, b64e(raw)); } catch (e) {}
      render(page);
    }, function () { err.textContent = "비밀번호가 맞지 않습니다."; btn.disabled = false; });
  });
})();
</script>
</body>
</html>
"""


def b64(data):
    return base64.b64encode(data).decode("ascii")


def derive_key(password):
    return hashlib.pbkdf2_hmac("sha256", password.strip().encode("utf-8"), SALT, ITERATIONS, 32)


def encrypt_page(page_html, key, head_extra=""):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    iv = os.urandom(12)
    data = AESGCM(key).encrypt(iv, page_html.encode("utf-8"), None)
    payload = json.dumps({"salt": b64(SALT), "iter": ITERATIONS, "iv": b64(iv), "data": b64(data)})
    return LOCK_PAGE.replace("__HEAD__", head_extra).replace("__PAYLOAD__", payload)


def decrypt_page(locked_html, key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', locked_html, re.S)
    p = json.loads(m.group(1))
    plain = AESGCM(key).decrypt(base64.b64decode(p["iv"]), base64.b64decode(p["data"]), None)
    return plain.decode("utf-8")


# ---------------------------------------------------------------- 노트북 ↔ 인터넷 홈페이지 맞추기

def sync_stock_list(env):
    """종목목록.txt 가 바뀌었으면 인터넷 홈페이지의 비공개 설정(STOCKS_LIST)에도 반영합니다."""
    repo = env.get("GITHUB_REPO")
    if not repo:
        return
    content = STOCKS_FILE.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    try:
        if SYNC_MARK.read_text(encoding="utf-8").strip() == digest:
            return
    except OSError:
        pass
    gh = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    try:
        subprocess.run([gh, "secret", "set", "STOCKS_LIST", "--repo", repo], input=content,
                       capture_output=True, timeout=90, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        SYNC_MARK.write_text(digest, encoding="utf-8")
        log("  종목목록이 바뀌어 인터넷 홈페이지 설정에도 반영함")
    except Exception as e:
        log(f"  종목목록을 인터넷 홈페이지에 반영하지 못함 ({type(e).__name__})")


def backfill_from_site(env):
    """노트북이 꺼져 있던 날의 페이지를 인터넷 홈페이지에서 받아 뉴스기록 폴더에 채웁니다."""
    site, password = env.get("SITE_URL", "").rstrip("/"), env.get("PAGE_PASSWORD")
    if not site or not password:
        return 0
    try:
        dates = json.loads(http_get(f"{site}/archive/dates.json?t={int(time.time())}"))
    except Exception as e:
        log(f"  인터넷 홈페이지에서 지난 뉴스 목록을 못 가져옴 ({type(e).__name__})")
        return 0
    key, added = None, 0
    for d in dates[:ARCHIVE_DAYS]:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d)):
            continue
        target = ARCHIVE_DIR / f"{d}.html"
        if target.exists():
            continue
        try:
            key = key or derive_key(password)
            locked = http_get(f"{site}/archive/{d}.html").decode("utf-8")
            page = decrypt_page(locked, key).replace('href="../index.html"', f'href="../{MAIN_NAME}"')
            write_text(target, page)
            added += 1
        except Exception as e:
            log(f"  {d} 페이지 받기 실패 ({type(e).__name__})")
    if added:
        log(f"  노트북이 꺼져 있던 날 {added}일치를 인터넷 홈페이지에서 받아옴")
    return added


# ---------------------------------------------------------------- 실행

def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def archive_dates(folder, today):
    dates = {p.stem for p in folder.glob("*.html") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem)}
    dates.add(today)
    return sorted(dates, reverse=True)


def main():
    global PUBLIC_LOG
    if sys.stdout:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    site_dir = None
    if "--site" in sys.argv:
        site_dir = Path(sys.argv[sys.argv.index("--site") + 1]).resolve()
        PUBLIC_LOG = True
    check = "--check" in sys.argv

    trim_log()
    env = read_env()
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    stocks = load_stocks()
    log(f"시작: 종목 {len(stocks)}개" + (" (인터넷 홈페이지용)" if site_dir else ""))

    if site_dir is None and not check:
        sync_stock_list(env)
        backfill_from_site(env)

    results, failed = [], []
    for s in stocks:
        try:
            ko, en = collect(s)
            ok = True
        except Exception as e:
            label = f"종목 {s['id'][1:]}번" if PUBLIC_LOG else s["name"]
            detail = type(e).__name__ if PUBLIC_LOG else f"{type(e).__name__}: {e}"
            log(f"  {label}: 뉴스를 가져오지 못함 ({detail})")
            ko, en, ok = [], [], False
            failed.append(label)
        results.append({**s, "ko": ko, "en": en, "ok": ok})
        time.sleep(0.4)

    if check:
        for s in results:
            print(f"\n■ {s['name']}  (한국어 {len(s['ko'])}건, 영문 {len(s['en'])}건)")
            for it in s["ko"][:4] + s["en"][:2]:
                print(f"   - [{it['lang']}] {it['title']}  ({it['source']}, {ago(it['pub'], now)})")
        return 0

    if len(failed) == len(stocks):
        log("모든 종목 실패: 인터넷 연결 문제로 보입니다. 기존 페이지를 그대로 둡니다.")
        return 1

    if site_dir is not None:
        password = env.get("PAGE_PASSWORD")
        if not password:
            log("비밀번호(PAGE_PASSWORD)가 없어서 올리지 않습니다.")
            return 1
        key = derive_key(password)
        arch = site_dir / "archive"
        dates = archive_dates(arch, today)
        opts = {"main_name": "index.html", "archive_name": "archive"}
        root_head, arch_head = head_icons(""), head_icons("../")
        write_text(arch / f"{today}.html",
                   encrypt_page(render(results, now, dates, True, head_extra=arch_head, **opts), key, arch_head))
        write_text(site_dir / "index.html",
                   encrypt_page(render(results, now, dates, False, head_extra=root_head, **opts), key, root_head))
        write_text(arch / "dates.json", json.dumps(dates))
        write_text(site_dir / "robots.txt", "User-agent: *\nDisallow: /\n")
        write_text(site_dir / ".nojekyll", "")
        write_text(site_dir / "manifest.webmanifest", json.dumps(MANIFEST, ensure_ascii=False, indent=1))
        (site_dir / "icons").mkdir(exist_ok=True)
        for name in ICON_FILES:
            if (ICON_DIR / name).exists():
                shutil.copyfile(ICON_DIR / name, site_dir / "icons" / name)
    else:
        write_text(DATA_DIR / f"{today}.json",
                   json.dumps({"generated": now.isoformat(), "stocks": results}, ensure_ascii=False, indent=1))
        dates = archive_dates(ARCHIVE_DIR, today)
        write_text(ARCHIVE_DIR / f"{today}.html", render(results, now, dates, in_archive=True))
        write_text(MAIN_PAGE, render(results, now, dates, in_archive=False))

    total = sum(len(s["ko"]) + len(s["en"]) for s in results)
    log(f"완료: 기사 {total}건 수집, 실패 {len(failed)}개 종목{(' (' + ', '.join(failed) + ')') if failed else ''}")

    if "--open" in sys.argv and site_dir is None:
        os.startfile(MAIN_PAGE)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"오류로 중단: {type(e).__name__}" + ("" if PUBLIC_LOG else f": {e}"))
        sys.exit(1)
