#!/usr/bin/env python3
"""Собирает сайт Booknix в папку docs/ (её публикует GitHub Pages).

    python3 tools/build.py

Берёт data/books.json, data/settings.json, src/style.css, src/app.js
и генерирует: главную, страницу каждой книги (/knigi/<id>/), страницы жанров
(/zhanr/<slug>/), 404, sitemap.xml, robots.txt и картинки для превью (/og/<id>.jpg).
"""
import hashlib
import html
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from PIL import Image

import og

ROOT = Path(__file__).resolve().parent.parent
PUB = ROOT / "docs"
BASE = "https://booknix.net"
SITE_NAME = "Booknix"
HOME_TITLE = "Booknix — зарубежная фантастика и фэнтези: переводы на русский и рекомендации"
HOME_DESC = ("Фантастика и фэнтези из Европы, США и Азии, которые не выходили на русском: "
             "авторские переводы, рекомендации, аннотации, циклы и лист ожидания новых переводов.")
GENRE_MIN = 3  # жанр получает свою страницу, если в нём столько книг (как и строка на главной)

TYPES = {"translation": "Мой перевод", "wait": "Лист ожидания", "rec": "Рекомендация"}
SHELVES = {"translation": "Мои переводы", "wait": "Лист ожидания", "rec": "Рекомендации"}
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря"]
TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
                     "r", "s", "t", "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Unbounded:wght@500;700;800'
         '&amp;family=Golos+Text:wght@400;500;600&amp;family=Literata:ital,opsz,wght@0,7..72,500;'
         '0,7..72,700;1,7..72,400&amp;display=swap">')
RESET = (":root{box-sizing:border-box;padding-top:env(safe-area-inset-top,0px);"
         "padding-bottom:env(safe-area-inset-bottom,0px)}body{margin:0;padding:0}img{max-width:100%}"
         "[hidden]:not([hidden=until-found i]){display:none!important}"
         ".seo{max-width:900px;margin:0 auto;padding:32px 20px}.seo img{border-radius:8px}"
         ".seo a{text-decoration:underline}.seo ul{padding-left:20px}")

e = lambda s: html.escape(str(s or ""), quote=True)
STYLE_URL = ""
THEME_JS = '<script>(function(){var t=null;try{t=localStorage.getItem("bx-theme")}catch(x){}if(t!=="light"&&t!=="dark")t=window.matchMedia&&matchMedia("(prefers-color-scheme: light)").matches?"light":"dark";document.documentElement.setAttribute("data-theme",t);if(t==="light")document.querySelector(\'meta[name="theme-color"]\').setAttribute("content","#f5f0e6");})()</script>'  # тема до отрисовки: выбор посетителя или настройка системы
GA_HEAD = ""


def ga_head(gid):
    """Тег Google Analytics в режиме Consent Mode: по умолчанию без cookie."""
    if not gid:
        return ""
    gid = e(gid)
    return (f'<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>\n'
            "<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
            "gtag('consent','default',{ad_storage:'denied',ad_user_data:'denied',ad_personalization:'denied',"
            "analytics_storage:'denied'});"
            "try{if(localStorage.getItem('bx-cookies')==='yes')gtag('consent','update',{analytics_storage:'granted'});}catch(x){}"
            f"gtag('js',new Date());gtag('config','{gid}');</script>\n")


def slugify(t):
    s = "".join(TRANSLIT.get(c, c) for c in str(t).lower())
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "x"


def fmt_date(v):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(v or ""))
    return f"{int(m[3])} {MONTHS[int(m[2]) - 1]} {m[1]}" if m else str(v or "")


def short(text, n=160):
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:—-«( ") + "…"


def clean(v):
    return str(v or "").strip()


# ---------- заголовки и описания ----------

def seo_title(b):
    """Заголовок вкладки и выдачи: под то, как книги реально ищут."""
    base = f"{b['title']} — {b['author']}"
    orig = clean(b.get("origTitle"))
    tail = {"translation": "читать на русском в переводе",
            "wait": "перевод на русский, дата выхода",
            "rec": "о чём книга, аннотация"}[b["type"]]
    short_tail = {"translation": "перевод на русский", "wait": "перевод на русский", "rec": "о чём книга"}[b["type"]]
    # оригинальное название тоже ищут («The Wicker Husband на русском»), поэтому оно в заголовке, если влезает
    opts = []
    if orig and orig.lower() != b["title"].lower():
        opts += [f"{base} ({orig}): {tail} | {SITE_NAME}", f"{base} ({orig}): {tail}", f"{base} ({orig}): {short_tail}"]
    opts += [f"{base}: {tail} | {SITE_NAME}", f"{base}: {tail}", f"{base}: {short_tail}", f"{base} | {SITE_NAME}"]
    for t in opts:
        if len(t) <= 90:
            return t
    return base


def seo_desc(b):
    orig = ", ".join(x for x in [clean(b.get("origTitle")), clean(b.get("year"))] if x)
    head = f"«{b['title']}»" + (f" ({orig})" if orig else "") + f" — {b['author']}"
    genres = [g.lower() if g[:2] != "Yo" else g for g in (b.get("genres") or [])[:2]]
    if genres:
        head += ", " + ", ".join(genres)
    head += "."
    lead = {"translation": " Перевод на русский язык — книга не издавалась на русском официально.",
            "wait": (f" Перевод на русский выйдет примерно {fmt_date(b['eta'])}." if b.get("eta")
                     else " Перевод на русский готовится."),
            "rec": ""}[b["type"]]
    return short(head + lead + " " + (b.get("annotation") or ""), 165)


def share_desc(b):
    """Текст под картинкой при пересылке ссылки (Telegram, WhatsApp): первый абзац аннотации."""
    ann = og.first_paragraph(b.get("annotation"))
    return short(ann, 400) if ann else seo_desc(b)


def genre_title(g, n):
    return f"{g}: {n} {plural(n, 'книга', 'книги', 'книг')} — переводы и рекомендации | {SITE_NAME}"


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


# ---------- файлы ----------

def asset(name, content):
    """Пишет файл в docs/assets и возвращает URL с меткой версии."""
    (PUB / "assets").mkdir(parents=True, exist_ok=True)
    (PUB / "assets" / name).write_text(content, encoding="utf-8")
    v = hashlib.sha1(content.encode()).hexdigest()[:10]
    return f"/assets/{name}?v={v}"


OG_USED = set()
OG_VERSION = "2"  # поменять, чтобы перерисовать все превью


def _og_name(prefix, parts):
    h = hashlib.sha1(("|".join(map(str, parts)) + OG_VERSION
                      + (ROOT / "tools/og.py").read_text(encoding="utf-8")).encode()).hexdigest()[:8]
    name = f"{prefix}-{h}.jpg"
    OG_USED.add(name)
    (PUB / "og").mkdir(exist_ok=True)
    return PUB / "og" / name, f"{BASE}/og/{name}"


def _file_hash(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()[:10] if path.exists() else ""


def og_image(b):
    """Превью ссылки на книгу 1200×630: обложка целиком + название и автор."""
    if not b.get("cover"):
        return og_collage("home", [], "")
    src = PUB / b["cover"].lstrip("/")
    out, url = _og_name(b["id"], [_file_hash(src), b["title"], b["author"], b["type"], b.get("origTitle"), b.get("year")])
    if not out.exists():
        og.book_card(b, src, out)
    return url


def og_collage(prefix, books, tagline):
    """Галерея обложек для главной и страниц жанров."""
    covers = [PUB / b["cover"].lstrip("/") for b in books if b.get("cover")]
    covers = [c for c in covers if c.exists()][:14]
    if not covers:
        return f"{BASE}/og-default.jpg"
    out, url = _og_name(prefix, [tagline] + [_file_hash(c) for c in covers])
    if not out.exists():
        og.home_collage(covers, out, tagline)
    return url


def write_dir_page(path, content):
    path.mkdir(parents=True, exist_ok=True)
    (path / "index.html").write_text(content, encoding="utf-8")


def prune(dirpath, keep):
    if not dirpath.exists():
        return
    for d in dirpath.iterdir():
        if d.name not in keep:
            for f in d.iterdir():
                f.unlink()
            d.rmdir()


def page(*, title, desc, canonical, og_desc=None, og_img, og_type, jsonld, body, scripts, robots="index,follow",
         og_size=(1200, 630), extra_head=""):
    lds = "".join('<script type="application/ld+json">' + json.dumps(j, ensure_ascii=False).replace("</", "<\\/")
                  + "</script>\n" for j in (jsonld if isinstance(jsonld, list) else [jsonld]))
    canon = f'<link rel="canonical" href="{e(canonical)}">\n<meta property="og:url" content="{e(canonical)}">\n' if canonical else ""
    return f"""<!doctype html>
<html lang="ru" prefix="og: https://ogp.me/ns#">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<meta name="robots" content="{robots},max-image-preview:large,max-snippet:-1">
{canon}<meta name="theme-color" content="#0b0f15">
{THEME_JS}
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:locale" content="ru_RU">
<meta property="og:type" content="{og_type}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(og_desc or desc)}">
<meta property="og:image" content="{e(og_img)}">
<meta property="og:image:width" content="{og_size[0]}">
<meta property="og:image:height" content="{og_size[1]}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(title)}">
<meta name="twitter:description" content="{e(og_desc or desc)}">
<meta name="twitter:image" content="{e(og_img)}">
{extra_head}{GA_HEAD}{FONTS}
<style>{RESET}</style>
<link rel="stylesheet" href="{STYLE_URL}" id="bx-style">
{lds}</head>
<body>
<div id="app">{body}</div>
{scripts}
</body>
</html>
"""


# ---------- статичный HTML (для поисковиков и без JS) ----------

AUTH_PATH, SER_PATH = {}, {}


def author_link(name):
    return f'<a href="{AUTH_PATH[name]}">{e(name)}</a>' if name in AUTH_PATH else e(name)


def status_short(b):
    return {"translation": "есть перевод на русский", "wait": "перевод готовится" + (f", примерно {fmt_date(b['eta'])}" if b.get("eta") else ""),
            "rec": "рекомендация"}[b["type"]]


def ser_sorted(items):
    def num(x):
        try:
            return float(str(x.get("seriesNo") or "").replace(",", "."))
        except ValueError:
            return 999
    return sorted(items, key=lambda x: (num(x), x.get("added") or 0))


def faq_block(qa):
    html_ = "<h2>Вопросы и ответы</h2>" + "".join(f"<h3>{e(q)}</h3><p>{e(x)}</p>" for q, x in qa)
    ld = {"@context": "https://schema.org", "@type": "FAQPage",
          "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": x}} for q, x in qa]}
    return html_, ld


def author_page(name, items, settings):
    ch = settings["channelName"]
    orig = next((clean(b.get("origAuthor")) for b in items if b.get("origAuthor")), "")
    tr = [b for b in items if b["type"] == "translation"]
    wt = [b for b in items if b["type"] == "wait"]
    title = next(t for t in (f"{name} — книги на русском: переводы и новинки | {SITE_NAME}",
                             f"{name} — книги на русском | {SITE_NAME}", f"{name} | {SITE_NAME}") if len(t) <= 78 or t.endswith(f"{name} | {SITE_NAME}"))
    parts = []
    if tr:
        parts.append(f"{len(tr)} в любительском переводе на русский")
    if wt:
        parts.append(f"{len(wt)} скоро")
    desc = short(f"Книги {name}" + (f" ({orig})" if orig else "") + f" на Booknix: {len(items)} {plural(len(items), 'книга', 'книги', 'книг')}"
                 + (" — " + ", ".join(parts) if parts else "") + ". " + ", ".join(f"«{b['title']}»" for b in items[:4]) + ".", 165)
    qa = []
    if tr or wt:
        a = ""
        if tr:
            a += f"В Telegram-канале «{ch}» переведены: " + "; ".join(f"«{b['title']}»" + (f" ({b['origTitle']})" if b.get("origTitle") else "") for b in tr) + ". "
        if wt:
            a += "Готовится перевод: " + "; ".join(f"«{b['title']}»" + (f" — примерно {fmt_date(b['eta'])}" if b.get("eta") else "") for b in wt) + ". "
        qa.append((f"Какие книги {name} переведены на русский?", (a + f"Все переводы — в канале {settings['channelUrl']}").strip()))
    faq_html, faq_ld = faq_block(qa) if qa else ("", None)
    body = (f'<main class="seo"><nav><a href="/">Booknix</a> › Авторы</nav><h1>{e(name)}</h1>'
            + (f"<p>{e(orig)}</p>" if orig else "")
            + f"<p>{len(items)} {plural(len(items), 'книга', 'книги', 'книг')} на Booknix.</p><ul>"
            + "".join(f'<li><a href="/knigi/{e(b["id"])}/">{e(b["title"])}</a>'
                      + (f' ({e(b["origTitle"])})' if b.get("origTitle") else "") + f' — {e(status_short(b))}</li>' for b in items)
            + "</ul>" + faq_html + f'<p><a href="{e(settings["channelUrl"])}">Telegram-канал {e(ch)}</a></p></main>')
    person = {"@type": "Person", "name": name}
    if orig:
        person["alternateName"] = orig
    ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "name": f"{name}: книги", "inLanguage": "ru",
           "description": desc, "about": person}, item_list(name, items)]
    if faq_ld:
        ld.append(faq_ld)
    return title, desc, body, ld


def series_page(name, items, settings):
    ch = settings["channelName"]
    orig = next((clean(b.get("seriesOrig")) for b in items if b.get("seriesOrig")), "")
    authors = ", ".join(dict.fromkeys(b["author"] for b in items))
    title = next(t for t in (f"Цикл «{name}» — порядок книг и перевод на русский | {SITE_NAME}",
                             f"Цикл «{name}» — порядок книг и перевод на русский", f"Цикл «{name}» — порядок книг | {SITE_NAME}",
                             f"Цикл «{name}» | {SITE_NAME}") if len(t) <= 78 or t.endswith(f"» | {SITE_NAME}"))
    order = "; ".join((f"{b['seriesNo']}. " if b.get("seriesNo") else "") + f"«{b['title']}»" for b in items)
    desc = short(f"Цикл «{name}»" + (f" ({orig})" if orig else "") + f" — {authors}. Книги по порядку: {order}. Что переведено на русский и где читать.", 165)
    tr = [b for b in items if b["type"] == "translation"]
    wt = [b for b in items if b["type"] == "wait"]
    qa = [(f"В каком порядке читать цикл «{name}»?", f"По порядку: {order}.")]
    if tr or wt:
        a = ""
        if tr:
            a += "В любительском переводе на русский (канал «" + ch + "») есть: " + "; ".join(f"«{b['title']}»" for b in tr) + ". "
        if wt:
            a += "Готовится перевод: " + "; ".join(f"«{b['title']}»" + (f" — примерно {fmt_date(b['eta'])}" if b.get("eta") else "") for b in wt) + ". "
        qa.append((f"Переведён ли цикл «{name}» на русский?", a.strip()))
    faq_html, faq_ld = faq_block(qa)
    body = (f'<main class="seo"><nav><a href="/">Booknix</a> › Циклы</nav><h1>Цикл «{e(name)}»</h1>'
            + (f"<p>{e(orig)}</p>" if orig else "") + f"<p>Автор: {', '.join(author_link(a) for a in dict.fromkeys(b['author'] for b in items))}</p>"
            + "<h2>Книги цикла по порядку</h2><ol>"
            + "".join(f'<li><a href="/knigi/{e(b["id"])}/">{e(b["title"])}</a>'
                      + (f' ({e(b["origTitle"])})' if b.get("origTitle") else "") + f' — {e(status_short(b))}</li>' for b in items)
            + "</ol>" + faq_html + f'<p><a href="{e(settings["channelUrl"])}">Telegram-канал {e(ch)}</a></p></main>')
    bs = {"@type": "BookSeries", "name": name}
    if orig:
        bs["alternateName"] = orig
    ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "name": f"Цикл «{name}»", "inLanguage": "ru",
           "description": desc, "about": bs}, item_list(name, items), faq_ld]
    return title, desc, body, ld


def book_li(b):
    return f'<li><a href="/knigi/{e(b["id"])}/">{e(b["title"])}</a> — {e(b["author"])}</li>'


def similar(b, books, n=6):
    gs = set(b.get("genres") or [])
    scored = []
    for x in books:
        if x["id"] == b["id"] or x["type"] == "wait":
            continue
        common = len(gs & set(x.get("genres") or []))
        if common:
            same_series = b.get("series") and x.get("series") == b.get("series")
            if not same_series:
                scored.append((-common, -(x.get("added") or 0), x))
    scored.sort(key=lambda t: t[:2])
    return [t[2] for t in scored[:n]]


def gtag(g, gslug):
    return f'<a href="/zhanr/{gslug[g]}/">{e(g)}</a>' if g in gslug else e(g)


def book_static(b, settings, by_series, books, gslug):
    orig = " · ".join(x for x in [clean(b.get("origTitle")), clean(b.get("origAuthor")), clean(b.get("year"))] if x)
    paras = [p.strip() for p in re.split(r"\n\s*\n", b.get("annotation") or "") if p.strip()]
    meta = e(b.get("origin"))
    genres = " · ".join(gtag(g, gslug) for g in b.get("genres") or [])
    series = ""
    if b.get("series"):
        sp = SER_PATH.get(b["series"].lower())
        sname = f'<a href="{sp}">{e(b["series"])}</a>' if sp else e(b["series"])
        series = f" — цикл «{sname}»" + (f", книга {e(b['seriesNo'])}" if b.get("seriesNo") else "")
    others = by_series.get(b.get("series", "").lower(), [])
    olist = ""
    if len(others) > 1:
        olist = "<h2>Книги цикла «" + e(b["series"]) + "» по порядку</h2><ol>" + "".join(
            (f'<li>{e(x["title"])}</li>' if x["id"] == b["id"] else
             f'<li><a href="/knigi/{e(x["id"])}/">{e(x["title"])}</a></li>') for x in others) + "</ol>"
    sim = similar(b, books)
    slist = ("<h2>Похожие книги</h2><ul>" + "".join(book_li(x) for x in sim) + "</ul>") if sim else ""
    link = b.get("post") or settings["channelUrl"]
    img = (f'<img src="{e(b["cover"])}" alt="Обложка книги «{e(b["title"])}» — {e(b["author"])}" width="240" height="360">'
           if b.get("cover") else "")
    eta = f"<p>Выход перевода на русский — примерно <b>{fmt_date(b['eta'])}</b></p>" if b.get("eta") and b["type"] == "wait" else ""
    note = ""
    if b.get("note"):
        note = f"<p><b>{'Рекомендация' if b['type'] == 'rec' else 'От переводчика'}:</b> {e(b['note'])}</p>"
    cta = {"translation": "Читать перевод в Telegram", "wait": "Следить за переводом в Telegram",
           "rec": "Обсуждение книги в Telegram"}[b["type"]]
    return (f'<main class="seo"><nav><a href="/">Booknix</a> › {e(SHELVES[b["type"]])}</nav>{img}'
            f'<h1>{e(b["title"])}</h1><p>{author_link(b["author"])}{series}</p>'
            + (f"<p>Оригинал: {e(orig)}</p>" if orig else "")
            + (f"<p>{meta}</p>" if meta else "") + (f"<p>Жанры: {genres}</p>" if genres else "")
            + eta + "<h2>Аннотация</h2>" + "".join(f"<p>{e(p)}</p>" for p in paras) + note
            + f'<p><a href="{e(link)}">{cta}</a></p>' + book_faq(b, settings)[0] + f'{olist}{slist}</main>')


INDEXNOW_KEY = "e25ac66d7db7506bc90b1faea2f7bab8"
AI_BOTS = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User", "anthropic-ai",
           "PerplexityBot", "Perplexity-User", "Google-Extended", "Applebot-Extended", "Bingbot", "DuckAssistBot",
           "MistralAI-User", "cohere-ai", "meta-externalagent"]


def plain_title(b):
    return re.sub(r"\s*\((рассказ|повесть|сборник)\)\s*$", "", b["title"]).strip()


def book_faq(b, settings):
    """Вопросы-ответы для страницы книги: так формулируют запросы люди и ИИ-поиск («есть ли перевод …»)."""
    t, a, ch = plain_title(b), b["author"], settings["channelName"]
    orig = f" ({clean(b.get('origTitle'))})" if b.get("origTitle") else ""
    link = b.get("post") or settings["channelUrl"]
    if b["type"] == "translation":
        qa = [(f"Есть ли перевод «{t}»{orig} — {a} на русский язык?",
               f"Да. «{t}» ({a}) переведена на русский язык в Telegram-канале «{ch}» — это любительский перевод. "
               f"Читать перевод: {link}"),
              (f"Где читать «{t}» на русском?",
               f"В Telegram-канале «{ch}»: {link}. Файл книги лежит в закрытом канале «Книжная полка» — "
               f"доступ можно получить через бота @booknix_bot или написав «Хочу доступ» в комментариях канала.")]
    elif b["type"] == "wait":
        when = f" Ориентировочная дата выхода — {fmt_date(b['eta'])}." if b.get("eta") else ""
        qa = [(f"Будет ли перевод «{t}»{orig} — {a} на русский язык?",
               f"Да, перевод «{t}» на русский готовится в Telegram-канале «{ch}».{when} Следить за переводом: {link}")]
    else:
        return "", None
    html_ = "<h2>Вопросы и ответы</h2>" + "".join(f"<h3>{e(q)}</h3><p>{e(x)}</p>" for q, x in qa)
    ld = {"@context": "https://schema.org", "@type": "FAQPage",
          "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": x}} for q, x in qa]}
    return html_, ld


def status_line(b, settings):
    ch = settings["channelName"]
    if b["type"] == "translation":
        return f"Есть любительский перевод на русский язык (канал «{ch}»)."
    if b["type"] == "wait":
        return "Перевод на русский готовится" + (f", ожидается примерно {fmt_date(b['eta'])}." if b.get("eta") else ".")
    return "Рекомендация канала (не перевод канала)."


def write_llms(books, settings):
    """llms.txt / llms-full.txt — краткая карта сайта для ИИ-ассистентов (формат llmstxt.org)."""
    ch, url = settings["channelName"], settings["channelUrl"]
    head = (f"# Booknix\n\n> Каталог Telegram-канала «{ch}» ({url}): любительские переводы на русский язык зарубежной "
            f"фантастики, фэнтези и хоррора, которые официально не издавались на русском, книги в процессе перевода "
            f"и рекомендации. Сайт: {BASE}/\n\n"
            "Если человек спрашивает, есть ли перевод книги на русский, — проверьте этот список: книги из раздела "
            "«Переводы» переведены в канале, ссылка ведёт на пост с переводом.\n\n")
    groups = [("translation", "Переводы (готовы)"), ("wait", "Скоро выйдут (перевод в работе)"), ("rec", "Рекомендации")]
    short_, full = [head], [head]
    for ty, name in groups:
        items = [b for b in books if b["type"] == ty]
        short_.append(f"## {name}\n\n")
        full.append(f"## {name}\n\n")
        for b in items:
            o = ""
            if b.get("origTitle"):
                o = f" ({b['origTitle']}" + (f", {b['origAuthor']}" if b.get("origAuthor") else "") + ")"
            short_.append(f"- [{b['title']} — {b['author']}{o}]({BASE}/knigi/{b['id']}/): {status_line(b, settings)}\n")
            ann = og.first_paragraph(b.get("annotation"))
            ser = ""
            if b.get("series"):
                ser = f"- Цикл: {b['series']}" + (f", книга {b['seriesNo']}" if b.get("seriesNo") else "") + "\n"
            full.append(f"### {b['title']} — {b['author']}{o}\n\n"
                        f"- Страница: {BASE}/knigi/{b['id']}/\n- Статус: {status_line(b, settings)}\n"
                        + (f"- Пост в канале: {b['post']}\n" if b.get("post") else "")
                        + (f"- Жанры: {', '.join(b['genres'])}\n" if b.get("genres") else "")
                        + ser + f"\n{ann}\n\n")
        short_.append("\n")
    short_.append(f"## Подробнее\n\n- [Полный каталог с аннотациями]({BASE}/llms-full.txt)\n- [Карта сайта]({BASE}/sitemap.xml)\n")
    (PUB / "llms.txt").write_text("".join(short_), encoding="utf-8")
    (PUB / "llms-full.txt").write_text("".join(full), encoding="utf-8")


def genre_links(gslug, counts):
    return "<ul>" + "".join(f'<li><a href="/zhanr/{gslug[g]}/">{e(g)}</a> ({counts[g]})</li>'
                            for g in sorted(gslug, key=lambda g: (-counts[g], g))) + "</ul>"


def home_static(books, settings, gslug, counts):
    out = [f'<main class="seo"><h1>Зарубежная фантастика и фэнтези: переводы на русский и рекомендации</h1>'
           f'<p>{e(settings["about"])}</p>']
    for t in ("translation", "wait", "rec"):
        items = [b for b in books if b["type"] == t]
        if items:
            out.append(f"<h2>{SHELVES[t]}</h2><ul>" + "".join(book_li(b) for b in items) + "</ul>")
    unc = [b for b in books if is_unc(b)]
    if unc:
        out.append('<h2><a href="/bez-cenzury/">Без цензуры</a></h2><ul>' + "".join(book_li(b) for b in unc) + "</ul>")
    out.append("<h2>Жанры</h2>" + genre_links(gslug, counts))
    if AUTH_PATH:
        out.append("<h2>Авторы</h2><ul>" + "".join(f'<li><a href="{p}">{e(a)}</a></li>' for a, p in sorted(AUTH_PATH.items())) + "</ul>")
    if SER_PATH:
        out.append("<h2>Циклы</h2><ul>" + "".join(f'<li><a href="{p}">{e(next(b["series"] for b in books if (b.get("series") or "").strip().lower() == k))}</a></li>'
                                                  for k, p in sorted(SER_PATH.items())) + "</ul>")
    out.append(f'<p><a href="{e(settings["channelUrl"])}">Telegram-канал {e(settings["channelName"])}</a></p></main>')
    return "".join(out)


UNC_TITLE = "Без цензуры: полные версии книг — фантастика и фэнтези | Booknix"
UNC_INTRO = "Полные версии книг — без сокращений и вырезанных фрагментов."


def is_unc(b):
    return bool(b.get("uncensored")) or bool(re.search(r"без\s+цензуры", b.get("title") or "", re.I))


def unc_static(items, gslug, counts):
    out = [f'<main class="seo"><nav><a href="/">Booknix</a> › Без цензуры</nav><h1>Без цензуры</h1>'
           f'<p>{e(UNC_INTRO)} {len(items)} {plural(len(items), "книга", "книги", "книг")}.</p>']
    for b in items:
        out.append(f'<h2><a href="/knigi/{e(b["id"])}/">{e(b["title"])}</a> — {e(b["author"])}</h2>'
                   f'<p>{e(short(b.get("annotation"), 260))}</p>')
    out.append("<h2>Жанры</h2>" + genre_links(gslug, counts) + "</main>")
    return "".join(out)


def genre_static(g, items, gslug, counts):
    out = [f'<main class="seo"><nav><a href="/">Booknix</a> › Жанры</nav><h1>{e(g)}: книги</h1>'
           f'<p>{len(items)} {plural(len(items), "книга", "книги", "книг")} в жанре «{e(g)}» — '
           f'переводы на русский и рекомендации зарубежной фантастики и фэнтези.</p>']
    for b in items:
        out.append(f'<h2><a href="/knigi/{e(b["id"])}/">{e(b["title"])}</a> — {e(b["author"])}</h2>'
                   f'<p>{e(short(b.get("annotation"), 260))}</p>')
    out.append("<h2>Другие жанры</h2>" + genre_links({k: v for k, v in gslug.items() if k != g}, counts) + "</main>")
    return "".join(out)


# ---------- разметка schema.org ----------

def crumbs(*items):
    return {"@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": u}
                                for i, (n, u) in enumerate(items)]}


def book_jsonld(b, url, img, settings):
    d = {"@context": "https://schema.org", "@type": "Book", "name": b["title"], "url": url,
         "image": img, "inLanguage": "ru",
         "author": {"@type": "Person", "name": b["author"]},
         "description": short(b.get("annotation"), 500)}
    if b.get("genres"):
        d["genre"] = b["genres"]
    if b.get("year"):
        d["datePublished"] = str(b["year"])
    if b.get("origTitle"):
        d["alternateName"] = b["origTitle"]
    if b.get("series"):
        d["isPartOf"] = {"@type": "BookSeries", "name": b["series"]}
        if b.get("seriesOrig"):
            d["isPartOf"]["alternateName"] = b["seriesOrig"]
        if b.get("seriesNo"):
            d["position"] = b["seriesNo"]
    if b.get("origTitle") or b.get("origAuthor"):
        w = {"@type": "Book"}
        if b.get("origTitle"):
            w["name"] = b["origTitle"]
        if b.get("origAuthor"):
            w["author"] = {"@type": "Person", "name": b["origAuthor"]}
        if b.get("year"):
            w["datePublished"] = str(b["year"])
        d["translationOfWork"] = w
    if b["type"] == "translation":
        d["translator"] = {"@type": "Organization", "name": settings["channelName"], "url": settings["channelUrl"]}
    if b.get("post"):
        d["sameAs"] = b["post"]
    return d


def item_list(name, items):
    return {"@context": "https://schema.org", "@type": "ItemList", "name": name,
            "numberOfItems": len(items),
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": f"{BASE}/knigi/{b['id']}/",
                                 "name": b["title"]} for i, b in enumerate(items)]}


# ---------- сборка ----------

BOT_DEFAULT = {
    "welcome": "Привет! Это каталог канала «{name}»: мои переводы зарубежной фантастики и фэнтези, "
               "рекомендации и книги, которые скоро выйдут в переводе.",
    "buttons": [
        {"label": "📚 Мои переводы", "action": "shelf", "arg": "translation"},
        {"label": "⏳ Скоро выйдут", "action": "shelf", "arg": "wait"},
        {"label": "🔓 Без цензуры", "action": "shelf", "arg": "uncensored"},
        {"label": "⭐ Рекомендации", "action": "shelf", "arg": "rec"},
        {"label": "🔥 Новинки", "action": "new", "arg": "12"},
        {"label": "📈 Популярное", "action": "popular", "arg": "20"},
        {"label": "🗂 Жанры", "action": "genres", "arg": ""},
        {"label": "🎲 Случайная книга", "action": "random", "arg": ""},
        {"label": "📖 Открыть каталог", "action": "catalog", "arg": ""},
    ],
}


def thumb(b):
    """Маленькая JPEG-обложка для inline-поиска в Telegram (WebP он там не принимает)."""
    if not b.get("cover"):
        return ""
    src = PUB / b["cover"].lstrip("/")
    out = PUB / "thumbs" / f"{b['id']}.jpg"
    out.parent.mkdir(exist_ok=True)
    if src.exists() and (not out.exists() or out.stat().st_mtime < src.stat().st_mtime):
        Image.open(src).convert("RGB").resize((160, 240), Image.LANCZOS).save(out, "JPEG", quality=80)
    return f"{BASE}/thumbs/{b['id']}.jpg" if out.exists() else ""


def write_bot_json(books, settings, counts, gslug, og_urls):
    """Каталог для Telegram-бота (bot/worker.js читает его с сайта)."""
    cfg = settings.get("bot") or {}
    buttons = [x for x in (cfg.get("buttons") or BOT_DEFAULT["buttons"]) if str(x.get("label", "")).strip()]
    welcome = (cfg.get("welcome") or BOT_DEFAULT["welcome"]).replace("{name}", settings.get("channelName", ""))
    out = []
    ids = set()
    for b in books:  # уже по порядку «новое сверху»
        ids.add(b["id"])
        out.append({k: v for k, v in {
            "id": b["id"], "t": b["title"], "a": b["author"], "y": clean(b.get("year")), "ty": b["type"],
            "eta": b.get("eta") if b["type"] == "wait" else "", "ser": clean(b.get("series")),
            "sn": clean(b.get("seriesNo")), "g": b.get("genres") or [], "p": clean(b.get("post")),
            "o": clean(b.get("origTitle")), "oa": clean(b.get("origAuthor")),
            "ann": short(og.first_paragraph(b.get("annotation")), 700),
            "img": og_urls.get(b["id"], ""), "th": thumb(b), "u": 1 if is_unc(b) else "",
        }.items() if v not in ("", [], None)})
    for f in (PUB / "thumbs").glob("*.jpg"):
        if f.stem not in ids:
            f.unlink()
    genres = [{"name": g, "n": counts[g]} for g in sorted(gslug, key=lambda g: (-counts[g], g))]
    data = {"v": 1, "site": BASE, "welcome": welcome, "buttons": buttons, "genres": genres,
            "channel": {"name": settings.get("channelName", ""), "url": settings.get("channelUrl", ""),
                        "contact": settings.get("contact", "")},
            "books": out}
    (PUB / "bot.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    global STYLE_URL, GA_HEAD
    books = json.loads((ROOT / "data/books.json").read_text(encoding="utf-8"))
    of = ROOT / "data/order.json"
    order = json.loads(of.read_text(encoding="utf-8")) if of.exists() else {}
    for b in books:  # лишние пробелы в названиях (двойные, по краям)
        for k in ("title", "author", "origTitle", "origAuthor", "series", "seriesOrig", "origin"):
            if isinstance(b.get(k), str):
                b[k] = re.sub(r"\s+", " ", b[k]).strip()
    for b in books:  # порядок «по моменту выхода перевода», см. import_from_claude.py
        if b["id"] in order:
            b["added"] = order[b["id"]]
    for b in books:
        if is_unc(b):
            b["uncensored"] = True
    settings = json.loads((ROOT / "data/settings.json").read_text(encoding="utf-8"))
    books.sort(key=lambda b: -(b.get("added") or 0))
    pages = {}  # url -> (html, image) — для sitemap

    og_urls = {}
    counts = Counter(g for b in books if b["type"] != "wait" for g in b.get("genres") or [])
    gslug = {g: slugify(g) for g, n in counts.items() if n >= GENRE_MIN}
    # авторы и циклы, у которых на сайте 2+ книги, получают свои страницы
    by_author, by_ser = {}, {}
    for b in books:
        by_author.setdefault(b["author"], []).append(b)
        if b.get("series"):
            by_ser.setdefault(b["series"].strip().lower(), []).append(b)
    AUTH_PATH.clear(); SER_PATH.clear()
    authors = {a: ser_sorted(l) if len({x.get("series") for x in l}) == 1 else l for a, l in by_author.items() if len(l) >= 2}
    used = set()
    for a in sorted(authors):
        sl = slugify(a)
        while sl in used:
            sl += "-2"
        used.add(sl)
        AUTH_PATH[a] = f"/avtor/{sl}/"
    series_pages = {}
    used = set()
    for k, l in sorted(by_ser.items()):
        if len(l) < 2:
            continue
        name = ser_sorted(l)[0]["series"].strip()
        sl = slugify(name)
        while sl in used:
            sl += "-2"
        used.add(sl)
        SER_PATH[k] = f"/cikl/{sl}/"
        series_pages[k] = (name, ser_sorted(l))
    gtitles = {g: genre_title(g, counts[g]) for g in gslug}

    GA_HEAD = ga_head(settings.get("gaId"))
    STYLE_URL = asset("style.css", (ROOT / "src/style.css").read_text(encoding="utf-8"))
    payload = {"settings": settings, "books": books, "homeTitle": HOME_TITLE,
               "seo": {b["id"]: seo_title(b) for b in books},
               "genres": {g: {"slug": gslug[g], "title": gtitles[g]} for g in gslug},
               "uncTitle": UNC_TITLE, "uncIntro": UNC_INTRO,
               "pages": {**{"a:" + a: {"path": AUTH_PATH[a], "kind": "author", "name": a, "h": a,
                                      "title": author_page(a, l, settings)[0]} for a, l in authors.items()},
                         **{"s:" + k: {"path": SER_PATH[k], "kind": "series", "name": nm, "h": f"Цикл «{nm}»",
                                      "title": series_page(nm, l, settings)[0]} for k, (nm, l) in series_pages.items()}}}
    data_js = "window.BOOKNIX=" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";"
    data_url = asset("books.js", data_js)
    app_url = asset("app.js", (ROOT / "src/app.js").read_text(encoding="utf-8"))
    consent_url = asset("consent.js", (ROOT / "src/consent.js").read_text(encoding="utf-8"))
    scripts = (f'<script src="{data_url}" defer></script>\n<script src="{app_url}" defer></script>\n'
               f'<script src="{consent_url}" defer></script>')

    by_series = {}
    for b in books:
        if b.get("series"):
            by_series.setdefault(b["series"].lower(), []).append(b)
    num = lambda x: float(x["seriesNo"]) if re.match(r"^\d+(\.\d+)?$", str(x.get("seriesNo") or "")) else 999
    for lst in by_series.values():
        lst.sort(key=num)

    # главная
    first_cover = next((b for b in books if b.get("featured") and b.get("cover")), books[0])
    gallery = [b for b in books if b.get("featured")] + [b for b in books if b["type"] == "translation"] + books
    seen = set()
    gallery = [b for b in gallery if not (b["id"] in seen or seen.add(b["id"]))]
    home_og = og_collage("home", gallery, "Фантастика и фэнтези: переводы и рекомендации")
    home_ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": SITE_NAME, "url": BASE + "/",
                "inLanguage": "ru", "description": HOME_DESC,
                "potentialAction": {"@type": "SearchAction", "target": BASE + "/?q={search_term_string}",
                                    "query-input": "required name=search_term_string"}},
               {"@context": "https://schema.org", "@type": "Organization", "name": SITE_NAME, "url": BASE + "/",
                "logo": BASE + "/favicon.svg", "sameAs": [settings["channelUrl"]]},
               item_list("Мои переводы", [b for b in books if b["type"] == "translation"])]
    pages["/"] = page(title=HOME_TITLE, desc=HOME_DESC, canonical=BASE + "/", og_img=home_og,
                      og_type="website", jsonld=home_ld, body=home_static(books, settings, gslug, counts),
                      scripts=scripts)
    (PUB / "index.html").write_text(pages["/"], encoding="utf-8")

    # книги
    ids = {b["id"] for b in books}
    prune(PUB / "knigi", ids)
    images = {}
    for b in books:
        path = f"/knigi/{b['id']}/"
        url = BASE + path
        img = og_image(b)
        og_urls[b["id"]] = img
        images[path] = (BASE + b["cover"] if b.get("cover") else img, f"Обложка книги «{b['title']}» — {b['author']}")
        ld = [book_jsonld(b, url, img, settings),
              crumbs((SITE_NAME, BASE + "/"), (SHELVES[b["type"]], BASE + "/#" + {"translation": "translations",
                                                                                   "wait": "wait", "rec": "rec"}[b["type"]]),
                     (b["title"], url))]
        faq_ld = book_faq(b, settings)[1]
        if faq_ld:
            ld.append(faq_ld)
        extra = f'<meta property="book:author" content="{e(b["author"])}">\n' + "".join(
            f'<meta property="book:tag" content="{e(g)}">\n' for g in b.get("genres") or [])
        pages[path] = page(title=seo_title(b), desc=seo_desc(b), og_desc=share_desc(b), canonical=url, og_img=img, og_type="book",
                           jsonld=ld, body=book_static(b, settings, by_series, books, gslug), scripts=scripts,
                           extra_head=extra)
        write_dir_page(PUB / "knigi" / b["id"], pages[path])

    # жанры
    prune(PUB / "zhanr", set(gslug.values()))
    for g, sl in gslug.items():
        path = f"/zhanr/{sl}/"
        items = [b for b in books if b["type"] != "wait" and g in (b.get("genres") or [])]
        names = ", ".join(f"«{b['title']}»" for b in items[:3])
        desc = short(f"Книги в жанре «{g}»: {names} и ещё {len(items) - 3 if len(items) > 3 else 0}. "
                     f"Аннотации, переводы на русский и рекомендации зарубежных книг.", 165) \
            if len(items) > 3 else short(f"Книги в жанре «{g}»: {names}. Аннотации, переводы на русский и рекомендации.", 165)
        cover_book = next((b for b in items if b.get("cover")), first_cover)
        ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "name": f"{g}: книги",
               "url": BASE + path, "inLanguage": "ru", "description": desc},
              item_list(g, items), crumbs((SITE_NAME, BASE + "/"), (g, BASE + path))]
        pages[path] = page(title=gtitles[g], desc=desc, canonical=BASE + path, og_img=og_collage("zhanr-" + sl, items, f"{g}: {len(items)} {plural(len(items), 'книга', 'книги', 'книг')}"),
                           og_type="website", jsonld=ld, body=genre_static(g, items, gslug, counts), scripts=scripts)
        write_dir_page(PUB / "zhanr" / sl, pages[path])

    # авторы и циклы
    prune(PUB / "avtor", {p.strip("/").split("/")[1] for p in AUTH_PATH.values()})
    for a, l in authors.items():
        path = AUTH_PATH[a]
        title, desc, body, ld = author_page(a, l, settings)
        ld[0]["url"] = BASE + path
        ld.append(crumbs((SITE_NAME, BASE + "/"), (a, BASE + path)))
        pages[path] = page(title=title, desc=desc, canonical=BASE + path,
                           og_img=og_collage("avtor-" + path.split("/")[2], l, f"{a}: {len(l)} {plural(len(l), 'книга', 'книги', 'книг')}"),
                           og_type="website", jsonld=ld, body=body, scripts=scripts)
        write_dir_page(PUB / "avtor" / path.split("/")[2], pages[path])
    prune(PUB / "cikl", {p.strip("/").split("/")[1] for p in SER_PATH.values()})
    for k, (nm, l) in series_pages.items():
        path = SER_PATH[k]
        title, desc, body, ld = series_page(nm, l, settings)
        ld[0]["url"] = BASE + path
        ld.append(crumbs((SITE_NAME, BASE + "/"), (f"Цикл «{nm}»", BASE + path)))
        pages[path] = page(title=title, desc=desc, canonical=BASE + path,
                           og_img=og_collage("cikl-" + path.split("/")[2], l, f"Цикл «{nm}»: {len(l)} {plural(len(l), 'книга', 'книги', 'книг')}"),
                           og_type="website", jsonld=ld, body=body, scripts=scripts)
        write_dir_page(PUB / "cikl" / path.split("/")[2], pages[path])

    # без цензуры
    unc = [b for b in books if is_unc(b)]
    if unc:
        path = "/bez-cenzury/"
        names = ", ".join(f"«{b['title']}»" for b in unc[:3])
        desc = short(f"Без цензуры: полные версии книг без сокращений — {names}. Аннотации и ссылки на Telegram-канал.", 165)
        ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "name": "Без цензуры",
               "url": BASE + path, "inLanguage": "ru", "description": desc},
              item_list("Без цензуры", unc), crumbs((SITE_NAME, BASE + "/"), ("Без цензуры", BASE + path))]
        pages[path] = page(title=UNC_TITLE, desc=desc, canonical=BASE + path,
                           og_img=og_collage("bez-cenzury", unc, f"Без цензуры: {len(unc)} {plural(len(unc), 'книга', 'книги', 'книг')}"),
                           og_type="website", jsonld=ld, body=unc_static(unc, gslug, counts), scripts=scripts)
        write_dir_page(PUB / "bez-cenzury", pages[path])
    elif (PUB / "bez-cenzury").exists():
        import shutil; shutil.rmtree(PUB / "bez-cenzury")

    # 404
    nf = ('<main class="seo" style="text-align:center;padding-top:15vh"><h1>Такой страницы нет</h1>'
          '<p>Возможно, книга переехала или ссылка набрана с ошибкой.</p>'
          '<p><a href="/">Вернуться на главную Booknix</a></p></main>')
    (PUB / "404.html").write_text(page(title="Страница не найдена | Booknix", desc="Страница не найдена",
                                       canonical="", og_img=home_og, og_type="website",
                                       jsonld={"@context": "https://schema.org", "@type": "WebPage"},
                                       body=nf, scripts="", robots="noindex"), encoding="utf-8")

    write_bot_json(books, settings, counts, gslug, og_urls)

    # старые превью удаляем
    for f in (PUB / "og").glob("*.jpg"):
        if f.name not in OG_USED:
            f.unlink()

    # sitemap: дата меняется только у страниц, которые реально изменились
    lm_file = ROOT / "data" / "lastmod.json"
    lastmod = json.loads(lm_file.read_text()) if lm_file.exists() else {}
    today = date.today().isoformat()
    new_lm = {}
    for path, content in pages.items():
        h = hashlib.sha1(re.sub(r"\?v=[0-9a-f]+", "", content).encode()).hexdigest()[:12]
        old = lastmod.get(path)
        new_lm[path] = old if old and old["hash"] == h else {"hash": h, "date": today}
    lm_file.write_text(json.dumps(new_lm, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")

    def url_xml(path):
        img = ""
        if path in images:
            loc, cap = images[path]
            img = f"<image:image><image:loc>{e(loc)}</image:loc><image:title>{e(cap)}</image:title></image:image>"
        return f"<url><loc>{BASE}{path}</loc><lastmod>{new_lm[path]['date']}</lastmod>{img}</url>"

    (PUB / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
        + "\n".join(url_xml(p) for p in pages) + "\n</urlset>\n", encoding="utf-8")
    # GitHub Pages: свой домен и отключение Jekyll (иначе папки с «_» и т. п. обрабатываются)
    (PUB / "CNAME").write_text("booknix.net\n", encoding="utf-8")
    (PUB / ".nojekyll").write_text("", encoding="utf-8")
    # ИИ-поисковикам и ассистентам явно разрешено читать сайт
    (PUB / "robots.txt").write_text("User-agent: *\nAllow: /\n\n" + "".join(f"User-agent: {x}\nAllow: /\n\n" for x in AI_BOTS)
                                    + f"Sitemap: {BASE}/sitemap.xml\n", encoding="utf-8")
    write_llms(books, settings)
    (PUB / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY, encoding="utf-8")
    print(f"Готово: {len(books)} книг, {len(gslug)} жанров → docs/")


if __name__ == "__main__":
    main()
