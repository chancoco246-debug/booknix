# -*- coding: utf-8 -*-
"""Передать боту уже готовый список (последний файл «Книжная полка без основного канала …csv»). Вход в Telegram не нужен."""
import csv, getpass, glob, json, os, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_URL = "https://booknix-bot.chancoco246.workers.dev"
files = sorted(glob.glob(os.path.join(HERE, "Книжная полка без основного канала *.csv")), key=os.path.getmtime)
if not files:
    print("Не нашёл файл со списком. Сначала запустите сверку (ЗАПУСК.bat).")
else:
    path = files[-1]
    with open(path, encoding="utf-8-sig") as f:
        ids = [int(r["id"]) for r in csv.DictReader(f, delimiter=";") if str(r.get("id", "")).strip().isdigit()]
    print(f"Файл: {os.path.basename(path)}\nЧеловек в списке: {len(ids)}")
    if ids and input("Передать боту? (д/н): ").strip().lower() in ("д", "да", "y", "l"):
        cfg_path = os.path.join(HERE, "sverka_config.json")
        try:
            cfg = json.load(open(cfg_path, encoding="utf-8"))
        except Exception:
            cfg = {}
        key = cfg.get("bot_key") or input("Ключ бота (часть ссылки проверки после key=; вставьте правой кнопкой мыши или Ctrl+V): ").strip()
        req = urllib.request.Request(BOT_URL + "/import", data=json.dumps({"ids": ids}).encode(), method="POST",
                                     headers={"content-type": "application/json", "x-booknix-key": key,
                                              "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BooknixSverka/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read().decode())
            print(f"\nБот принял {res.get('received')} человек. Он проверяет по 4 человека каждые 15 минут —"
                  f" всем дойдёт очередь примерно за {res.get('hours')} ч, после этого у каждого 24 часа.")
            if not cfg.get("bot_key") and input("Запомнить ключ на этом компьютере? (д/н): ").strip().lower() in ("д", "да", "y", "l"):
                cfg["bot_key"] = key
                json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        except urllib.error.HTTPError as e:
            print("\nБот отказал:", e.code, e.read().decode()[:200], "\nПроверьте ключ (ошибка 403 «неверный ключ»).")
        except Exception as e:
            print("\nНе удалось связаться с ботом:", e)
input("\nНажмите Enter, чтобы закрыть…")
