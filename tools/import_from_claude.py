#!/usr/bin/env python3
"""Забирает книги и обложки из HTML-файла сайта на claude.ai.

Использование:
    python3 tools/import_from_claude.py путь/к/index.html [папка_с_обложками]

Обложки на claude.ai лежат в хранилище артефакта (/_blob/<id>). Новые скачиваются
через read_asset в папку и передаются вторым аргументом; уже известные не скачиваются.

Что делает:
  * вынимает данные книг из <script id="booknix-data">;
  * сохраняет обложки в docs/covers/<id>.webp (360x540, сжатие WebP);
  * записывает data/books.json и data/settings.json;
  * удаляет обложки книг, которых больше нет.
"""
import base64
import hashlib
import io
import json
import re
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
COVERS = ROOT / "docs" / "covers"
DATA = ROOT / "data"
COVER_W, COVER_H = 360, 540


def save_cover(book_id: str, data_uri: str = "", raw: bytes = b"") -> str:
    if not raw:
        raw = base64.b64decode(data_uri.split(",", 1)[1])
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    # обрезка под 2:3 и уменьшение
    w, h = img.size
    target = COVER_W / COVER_H
    if w / h > target:
        nw = int(h * target)
        img = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    elif w / h < target:
        nh = int(w / target)
        img = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    img = img.resize((COVER_W, COVER_H), Image.LANCZOS)
    out = COVERS / f"{book_id}.webp"
    img.save(out, "WEBP", quality=78, method=6)
    return f"/covers/{book_id}.webp"


def find_asset(asset_dir, asset_id):
    """Файл обложки, скачанный из хранилища артефакта (read_asset): имя начинается с id ассета."""
    if not asset_dir:
        return None
    for f in Path(asset_dir).rglob("*"):
        if f.is_file() and f.name.startswith(asset_id):
            return f
    return None


def main(path: str, asset_dir: str = "") -> None:
    html = Path(path).read_text(encoding="utf-8")
    m = re.search(r'<script type="application/json" id="booknix-data">(.*?)</script>', html, re.S)
    if not m:
        sys.exit("В файле не найдены данные книг (booknix-data).")
    state = json.loads(m.group(1))
    # код сайта на claude.ai не менялся? (иначе изменения надо перенести в src/)
    cf = DATA / "claude_code.json"
    if cf.exists():
        ref = json.loads(cf.read_text(encoding="utf-8"))
        for key, rx in (("app", r'<script id="bx-app">(.*?)</script>'), ("css", r'<style id="bx-style">(.*?)</style>')):
            mm = re.search(rx, html, re.S)
            if mm and hashlib.sha1(mm.group(1).strip().encode()).hexdigest() != ref.get(key):
                print(f"ВНИМАНИЕ: код ({key}) версии на claude.ai изменился — перенести изменения в src/")
    bf = DATA / "books.json"
    old_types = {b["id"]: b.get("type") for b in json.loads(bf.read_text(encoding="utf-8"))} if bf.exists() else {}
    COVERS.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)

    # откуда взята каждая обложка: "/_blob/<id>" (хранилище артефакта) или "data:<sha1>"
    sf_src = DATA / "cover_src.json"
    cover_src = json.loads(sf_src.read_text(encoding="utf-8")) if sf_src.exists() else {}
    missing = []
    keep = set()
    books = []
    for b in state["books"]:
        cover = b.get("cover") or ""
        webp = COVERS / f"{b['id']}.webp"
        if cover.startswith("data:image/"):
            key = "data:" + hashlib.sha1(cover.encode()).hexdigest()
            if cover_src.get(b["id"]) != key or not webp.exists():
                save_cover(b["id"], cover)
            cover_src[b["id"]] = key
            b["cover"] = f"/covers/{b['id']}.webp"
        elif re.match(r"^/_blob/[\w.-]+$", cover):
            asset_id = cover.split("/")[-1]
            if cover_src.get(b["id"]) == cover and webp.exists():
                pass  # не менялась
            elif b["id"] not in cover_src or str(cover_src.get(b["id"], "")).startswith("data:"):
                # обложка только что переехала в хранилище: картинка та же, что уже есть на сайте
                if not webp.exists():
                    f = find_asset(asset_dir, asset_id)
                    if not f:
                        missing.append((b["title"], asset_id))
                        continue
                    save_cover(b["id"], raw=f.read_bytes())
            else:
                f = find_asset(asset_dir, asset_id)
                if not f:
                    missing.append((b["title"], asset_id))
                    continue
                save_cover(b["id"], raw=f.read_bytes())
            cover_src[b["id"]] = cover
            b["cover"] = f"/covers/{b['id']}.webp"
        elif cover and not cover.startswith("/covers/"):
            b["cover"] = ""
        if b.get("cover"):
            keep.add(Path(b["cover"]).name)
        if b.get("type") == "progress":
            b["type"] = "wait"
        books.append(b)

    if missing:
        print("НУЖНЫ ОБЛОЖКИ (скачать read_asset и запустить снова с папкой):")
        for t, a in missing:
            print(f"  {a}  — {t}")
        sys.exit(2)
    sf_src.write_text(json.dumps(cover_src, ensure_ascii=False, indent=1), encoding="utf-8")

    for f in COVERS.glob("*.webp"):
        if f.name not in keep:
            f.unlink()

    # Книга перешла из «Листа ожидания» в «Мои переводы» — поднимаем её наверх «Нового» и «Моих переводов»,
    # как будто она добавлена сейчас. Порядок хранится в data/order.json и применяется при сборке.
    of = DATA / "order.json"
    order = json.loads(of.read_text(encoding="utf-8")) if of.exists() else {}
    top = max([b.get("added") or 0 for b in books] + list(order.values()) + [0])
    for b in books:
        if b.get("type") == "translation" and old_types.get(b["id"]) in ("wait", "progress"):
            top += 0.5
            order[b["id"]] = top
            print(f"Перевод готов, книга поднята наверх: {b['title']}")
    ids = {b["id"] for b in books}
    order = {k: v for k, v in order.items() if k in ids}
    of.write_text(json.dumps(order, ensure_ascii=False, indent=1), encoding="utf-8")

    books.sort(key=lambda b: -(b.get("added") or 0))
    (DATA / "books.json").write_text(json.dumps(books, ensure_ascii=False, indent=1), encoding="utf-8")
    # настройки, которых нет в версии на claude.ai (например, gaId), сохраняем
    sf = DATA / "settings.json"
    settings = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
    settings.update(state["settings"])
    sf.write_text(json.dumps(settings, ensure_ascii=False, indent=1), encoding="utf-8")
    size = sum(f.stat().st_size for f in COVERS.glob("*.webp"))
    print(f"Книг: {len(books)}, обложек: {len(keep)}, вес обложек: {size/1024/1024:.1f} МБ")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else "")
