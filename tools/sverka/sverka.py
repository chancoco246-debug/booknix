# -*- coding: utf-8 -*-
"""
Booknix — сверка подписчиков.

Находит тех, кто подписан на «Книжную полку» (закрытый канал), но НЕ подписан на основной канал.
Работает под вашим аккаунтом Telegram (как владелец каналов он видит списки подписчиков).
Программа ничего не меняет в каналах — только читает списки.

Ключи от my.telegram.org и вход в аккаунт остаются только на этом компьютере.
"""
import asyncio
import csv
import getpass
import json
import os
import sys
import urllib.request
from datetime import datetime

MAIN_CHANNEL = "fantastica_perevody"
BOT_URL = "https://booknix-bot.chancoco246.workers.dev"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "sverka_config.json")
SESSION = os.path.join(HERE, "sverka")  # файл sverka.session — это вход в ваш аккаунт, никому его не передавайте

try:
    from telethon import TelegramClient
    from telethon.errors import (UserNotParticipantError, SessionPasswordNeededError, PhoneCodeInvalidError,
                                 PhoneCodeExpiredError, PasswordHashInvalidError, FloodWaitError)
    from telethon.tl.functions.channels import GetFullChannelRequest, GetParticipantRequest
    from telethon.tl.types import Channel, ChannelParticipantsAdmins
except ImportError:
    print("Не установлена библиотека telethon. Запустите программу через файл ЗАПУСК.bat.")
    input("Нажмите Enter, чтобы закрыть…")
    sys.exit(1)


def ask(prompt, default=None):
    v = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    return v or (default or "")


def yes(prompt):
    return input(f"{prompt} (д/н): ").strip().lower() in ("д", "да", "y", "yes", "l")


async def password_step(client):
    for _ in range(3):
        pw = getpass.getpass("Облачный пароль Telegram (двухэтапная проверка; ввод не виден): ")
        if not pw:
            print("Пароль пустой — введите его (Настройки → Конфиденциальность → Двухэтапная проверка).")
            continue
        try:
            # после входа по QR-коду пароль проверяем напрямую (sign_in(password=…) так не умеет)
            from telethon.password import compute_check
            from telethon.tl.functions.account import GetPasswordRequest
            from telethon.tl.functions.auth import CheckPasswordRequest
            info = await client(GetPasswordRequest())
            r = await client(CheckPasswordRequest(compute_check(info, pw)))
            client._on_login(r.user)
            return True
        except PasswordHashInvalidError:
            print("Неверный пароль, попробуйте ещё раз.")
    return False


async def login_qr(client):
    try:
        import qrcode
    except ImportError:
        print("Нет библиотеки qrcode — запустите через ЗАПУСК.bat. Пробую вход по коду.")
        return False
    print("\nВход по QR-коду. На телефоне: Telegram → Настройки → Устройства → «Подключить устройство»")
    print("и наведите камеру на код ниже (если не читается — разверните окно на весь экран).\n")
    qr = await client.qr_login()
    for _ in range(5):
        q = qrcode.QRCode(border=1)
        q.add_data(qr.url)
        q.print_ascii(invert=True)
        try:
            await qr.wait(timeout=60)
            return True
        except SessionPasswordNeededError:
            return await password_step(client)
        except asyncio.TimeoutError:
            print("\nКод устарел, показываю новый…\n")
            await qr.recreate()
    return False


async def login_code(client):
    phone = ask("Ваш номер телефона в Telegram (например +351…)")
    try:
        await client.send_code_request(phone)
    except FloodWaitError as e:
        print(f"Telegram просит подождать {e.seconds // 60 + 1} мин перед новым кодом. Попробуйте вход по QR-коду.")
        return False
    except Exception as e:
        print("Telegram не отправил код:", e, "\nПопробуйте вход по QR-коду.")
        return False
    print("Код придёт в Telegram (в чат «Telegram» на другом устройстве). Не пересылайте его никому.")
    for _ in range(3):
        code = ask("Код из Telegram").replace(" ", "")
        if not code:
            continue
        try:
            await client.sign_in(phone=phone, code=code)
            return True
        except SessionPasswordNeededError:
            return await password_step(client)
        except PhoneCodeInvalidError:
            print("Неверный код, введите ещё раз (новый код не запрашиваю).")
        except PhoneCodeExpiredError:
            print("Код устарел. Запустите программу заново или войдите по QR-коду.")
            return False
    return False


async def login(client):
    await client.connect()
    if await client.is_user_authorized():
        return True
    print("\nКак войти в Telegram?\n  1. По QR-коду с телефона (рекомендую)\n  2. По коду из Telegram")
    if ask("Выберите 1 или 2", "1") != "2":
        if await login_qr(client):
            return True
    return await login_code(client)


def load_cfg():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_cfg(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


async def members(client, channel, label):
    full = await client(GetFullChannelRequest(channel))
    total = full.full_chat.participants_count or 0
    print(f"  {label}: подписчиков по данным Telegram — {total}. Загружаю…", flush=True)
    people = {}
    async for u in client.iter_participants(channel):
        people[u.id] = u
    if len(people) < total:
        # Telegram отдаёт список канала частями; добираем поиском по буквам
        print(f"    сразу отдали {len(people)}, добираю поиском по буквам…", flush=True)
        for ch in "абвгдеёжзийклмнопрстуфхцчшщэюяabcdefghijklmnopqrstuvwxyz0123456789_":
            async for u in client.iter_participants(channel, search=ch):
                people[u.id] = u
            if len(people) >= total:
                break
    print(f"    загружено {len(people)} из {total}")
    return people, total


async def in_channel(client, channel, user):
    try:
        await client(GetParticipantRequest(channel, user))
        return True
    except UserNotParticipantError:
        return False


def uname(u):
    name = " ".join(x for x in (getattr(u, "first_name", None), getattr(u, "last_name", None)) if x) or "(без имени)"
    return name, ("@" + u.username) if getattr(u, "username", None) else ""


async def main():
    print("=" * 64)
    print(" Booknix — сверка: кто на Книжной полке без основного канала")
    print("=" * 64)
    cfg = load_cfg()
    if not cfg.get("api_id"):
        print("\nНужны два кода с сайта my.telegram.org (один раз):")
        print("  1. Откройте https://my.telegram.org и войдите по номеру телефона.")
        print("  2. API development tools → заполните App title (любое, например Booknix) и Short name → Create.")
        print("  3. Скопируйте сюда api_id (число) и api_hash (длинная строка).\n")
        cfg["api_id"] = int(ask("api_id"))
        cfg["api_hash"] = ask("api_hash")
        save_cfg(cfg)

    client = TelegramClient(SESSION, cfg["api_id"], cfg["api_hash"], flood_sleep_threshold=600)
    if not await login(client):
        print("\nВойти не получилось. Если Telegram ругается на слишком много кодов — подождите пару часов")
        print("или войдите по QR-коду (пункт 1).")
        await client.disconnect()
        return
    me = await client.get_me()
    print(f"\nВы вошли как: {uname(me)[0]} {uname(me)[1]}")

    main_ch = await client.get_entity(MAIN_CHANNEL)
    if not (main_ch.creator or main_ch.admin_rights):
        print("Внимание: вы не администратор основного канала — проверка может не сработать.")

    # закрытый канал — выбрать из своих каналов
    priv = None
    if cfg.get("private_id"):
        try:
            priv = await client.get_entity(cfg["private_id"])
        except Exception:
            priv = None
    if priv is None:
        print("\nВаши каналы, где вы владелец или администратор:")
        chans = []
        async for d in client.iter_dialogs():
            e = d.entity
            if isinstance(e, Channel) and e.broadcast and (e.creator or e.admin_rights) and e.id != main_ch.id:
                chans.append(e)
                print(f"  {len(chans)}. {e.title}")
        if not chans:
            print("Не нашёл ни одного канала. Проверьте, что вы владелец Книжной полки.")
            return
        n = int(ask("Номер Книжной полки в этом списке"))
        priv = chans[n - 1]
        cfg["private_id"] = priv.id
        save_cfg(cfg)
    print(f"\nОсновной канал: {main_ch.title}\nКнижная полка:  {priv.title}\n")

    priv_people, priv_total = await members(client, priv, "Книжная полка")
    admins = set()
    async for a in client.iter_participants(priv, filter=ChannelParticipantsAdmins):
        admins.add(a.id)
    check = [u for uid, u in priv_people.items() if uid not in admins and not u.bot and not u.deleted]

    # каждого с полки проверяем точечно: подписан ли он на основной канал
    print(f"\n  Проверяю подписку на основной канал у {len(check)} человек (Telegram может притормаживать — это нормально)…", flush=True)
    only_priv = []
    for i, u in enumerate(check, 1):
        if not await in_channel(client, main_ch, u):
            only_priv.append(u)
        if i % 25 == 0:
            print(f"    проверено {i} из {len(check)}, без основного канала: {len(only_priv)}", flush=True)

    print("\n" + "-" * 64)
    print(f"На Книжной полке, но НЕ в основном канале: {len(only_priv)}")
    if len(priv_people) < priv_total:
        print(f"\n⚠ Telegram отдал {len(priv_people)} из {priv_total} подписчиков Книжной полки — остальных проверить не удалось.")
        print("  Их бот поймает сам, если они отпишутся от основного или перезайдут на полку.")
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
    out = os.path.join(HERE, f"Книжная полка без основного канала {stamp}.csv")
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "Имя", "Username"])
        for u in sorted(only_priv, key=lambda x: uname(x)[0].lower()):
            w.writerow([u.id, *uname(u)])
    for u in only_priv[:30]:
        print("  ", *uname(u))
    if len(only_priv) > 30:
        print(f"   … и ещё {len(only_priv) - 30} — полный список в файле")
    print(f"\nСписок сохранён: {out}")

    if only_priv and yes("\nПередать список боту? Он перепроверит каждого, предупредит и через 24 часа уберёт с Книжной полки (с разбаном)"):
        key = cfg.get("bot_key") or input("Ключ бота (часть ссылки проверки после key=; вставьте правой кнопкой мыши или Ctrl+V): ").strip()
        body = json.dumps({"ids": [u.id for u in only_priv]}).encode()
        req = urllib.request.Request(BOT_URL + "/import", data=body, method="POST",
                                     headers={"content-type": "application/json", "x-booknix-key": key,
                                              "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BooknixSverka/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read().decode())
            print(f"Бот принял {res.get('received')} человек. Он проверяет по 4 человека каждые 15 минут —"
                  f" всем дойдёт очередь примерно за {res.get('hours')} ч, после этого у каждого 24 часа.")
            if yes("Запомнить ключ бота на этом компьютере, чтобы не вводить в следующий раз"):
                cfg["bot_key"] = key
                save_cfg(cfg)
        except urllib.error.HTTPError as e:
            print("Бот отказал:", e.code, e.read().decode()[:200])
        except Exception as e:
            print("Не удалось связаться с ботом:", e)

    if yes("\nВыйти из аккаунта в этой программе? (в следующий раз снова попросит код из Telegram)"):
        await client.log_out()
        print("Вышли. Файл входа удалён.")
    await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nОстановлено.")
    except Exception as e:
        print("\nОшибка:", e)
    input("\nГотово. Нажмите Enter, чтобы закрыть…")
