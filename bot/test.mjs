// Проверка бота без Telegram: node bot/test.mjs  (нужен собранный docs/bot.json)
import fs from "node:fs";
import worker from "./worker.js";
import { DatabaseSync } from "node:sqlite";
// маленькая замена Cloudflare D1 поверх sqlite
const sq = new DatabaseSync(":memory:");
const stmt = (sql, args = []) => ({
  bind: (...a) => stmt(sql, a),
  first: async () => sq.prepare(sql).get(...args) ?? null,
  all: async () => ({ results: sq.prepare(sql).all(...args) }),
  run: async () => { const r = sq.prepare(sql).run(...args); return { success: true, meta: { changes: Number(r.changes) } }; },
});
const DB = { prepare: (sql) => stmt(sql), batch: async (list) => Promise.all(list.map((x) => x.run())) };

const env = {
  BOT_TOKEN: "T", WEBHOOK_SECRET: "S", SITE: "https://booknix.net",
  MAIN_CHANNEL: "@fantastica_perevody", PRIVATE_CHANNEL_ID: "-1009", PRIVATE_INVITE: "https://t.me/+join", DB,
};
// пользователи: 1 — подписан на оба, 2 — только на основной, 3 — ни на один
const SUBS = { "@fantastica_perevody": [1, 2, 777], "-1009": [1, 777, 601, 602] };
let calls = [];
globalThis.fetch = async (url, opt) => {
  url = String(url);
  if (url.endsWith("/bot.json")) return new Response(fs.readFileSync(new URL("../docs/bot.json", import.meta.url)));
  const m = /api\.telegram\.org\/botT\/(\w+)/.exec(url);
  if (!m) throw new Error("unexpected fetch " + url);
  const body = JSON.parse(opt.body);
  calls.push({ method: m[1], body });
  if (m[1] === "getChatMember") {
    const ok = (SUBS[body.chat_id] || []).includes(body.user_id);
    const st = body.user_id === 777 ? "administrator" : body.user_id === 1 && ok ? "creator" : ok ? "member" : "left";
    return Response.json({ ok: true, result: { status: st, can_invite_users: true, can_restrict_members: true } });
  }
  if (m[1] === "getChatMemberCount") return Response.json({ ok: true, result: body.chat_id === "-1009" ? 250 : 4200 });
  if (m[1] === "getMe") return Response.json({ ok: true, result: { id: 777, username: "booknix_bot" } });
  return Response.json({ ok: true, result: {} });
};
const pending = [];
const ctx = { waitUntil: (p) => pending.push(p) };
async function send(update, secret = "S") {
  calls = [];
  const r = await worker.fetch(new Request("https://bot.example/tg", {
    method: "POST", headers: { "x-telegram-bot-api-secret-token": secret }, body: JSON.stringify(update),
  }), env, ctx);
  await Promise.all(pending.splice(0));
  return { status: r.status, calls: calls.filter((c) => c.method !== "getChatMember") };
}
const msg = (uid, text) => ({ message: { message_id: 5, chat: { id: uid, type: "private" }, from: { id: uid }, text } });
const cb = (uid, data) => ({ callback_query: { id: "q", from: { id: uid }, data, message: { message_id: 9, chat: { id: uid }, text: "x" } } });
let fails = 0;
const check = (cond, label) => { console.log((cond ? "✓ " : "✗ ") + label); if (!cond) fails++; };
const kbAll = (c) => (c.body.reply_markup?.inline_keyboard || []).flat();
const cbOk = (c) => kbAll(c).every((b) => !b.callback_data || new TextEncoder().encode(b.callback_data).length <= 64);

let r = await send(msg(1, "/start"), "WRONG");
check(r.status === 403, "чужой запрос без секрета отклонён");

r = await send(msg(3, "/start"));
check(r.calls[0].method === "sendMessage" && /подписчикам/.test(r.calls[0].body.text) && kbAll(r.calls[0]).length === 3, "неподписанному — экран подписки с 3 кнопками");
r = await send(msg(2, "/start"));
check(kbAll(r.calls[0]).length === 2 && /закрытый/.test(r.calls[0].body.text), "подписан только на основной — просят вступить в закрытый");

r = await send(msg(1, "/start"));
const menu = r.calls[0];
check(menu.method === "sendMessage" && kbAll(menu).length >= 7, "подписчику — меню из кнопок");
check(kbAll(menu).some((b) => b.web_app), "в меню есть кнопка-мини-приложение");
console.log("   меню:", menu.body.reply_markup.inline_keyboard.map((row) => row.map((b) => b.text).join(" | ")).join(" / "));

r = await send(cb(1, "b:0"));
const list = r.calls.find((c) => c.method === "editMessageText");
check(list && /Мои переводы/.test(list.body.text) && cbOk(list), "кнопка «Мои переводы» — список, callback_data ≤ 64 байт");
console.log("   ", list.body.text, "|", kbAll(list).slice(0, 3).map((b) => b.text).join(" / "));

const k = kbAll(list).find((b) => /^k:/.test(b.callback_data || "")).callback_data;
r = await send(cb(1, k));
const card = r.calls.find((c) => c.method === "sendPhoto");
check(card && card.body.caption.length <= 1024 && /^https:\/\/booknix\.net\/og\//.test(card.body.photo), "карточка книги: фото + подпись ≤ 1024");
console.log("   подпись:", card.body.caption.split("\n").slice(0, 5).join(" ⏎ "));
console.log("   кнопки:", kbAll(card).map((b) => b.text).join(" / "));

r = await send(msg(1, "аберкромби"));
check(/Поиск/.test(r.calls[0].body.text) && kbAll(r.calls[0]).length === 4, "поиск «аберкромби» — 3 книги + меню");
r = await send(msg(1, "Пиранези"));
check(r.calls[0].method === "sendPhoto", "поиск «Пиранези» — сразу карточка");
r = await send(msg(1, "ыыыыы"));
check(/ничего не нашлось/.test(r.calls[0].body.text), "пустой поиск — подсказка");

r = await send(cb(1, "G:0"));
check(/Жанры/.test(r.calls.find((c) => c.method === "editMessageText").body.text), "список жанров");
r = await send(cb(1, "g:0:1"));
const gl = r.calls.find((c) => c.method === "editMessageText");
check(/Научная фантастика/.test(gl.body.text) && kbAll(gl).some((b) => /2 \//.test(b.text)), "жанр: вторая страница листается");

const ser = kbAll(card).find((b) => /^S:/.test(b.callback_data || ""));
if (ser) { r = await send(cb(1, ser.callback_data)); check(/Цикл/.test(r.calls.find((c) => c.method === "sendMessage" || c.method === "editMessageText").body.text), "книги цикла"); }

r = await send(cb(3, "b:0"));
check(r.calls.some((c) => c.method === "answerCallbackQuery") && r.calls.some((c) => /подписчикам/.test(c.body.text || "")), "кнопка у неподписанного — снова экран подписки");
r = await send(cb(3, "chk"));
check(r.calls[0].body.show_alert === true, "«Проверить» без подписки — предупреждение");

r = await send({ inline_query: { id: "i", from: { id: 1 }, query: "чайковски" } });
const iq = r.calls[0].body;
check(iq.results.length >= 3 && iq.results.every((x) => x.thumbnail_url && x.input_message_content.message_text.length < 4096), "inline-поиск: результаты с обложками");
r = await send({ inline_query: { id: "i", from: { id: 3 }, query: "чайковски" } });
check(r.calls[0].body.results.length === 0 && r.calls[0].body.button, "inline у неподписанного — кнопка «подпишитесь»");

r = await send({ chat_join_request: { chat: { id: -1009, title: "Книжная полка" }, from: { id: 2 }, user_chat_id: 2 } });
check(r.calls.some((c) => c.method === "approveChatJoinRequest"), "заявка подписчика основного канала одобрена");
r = await send({ chat_join_request: { chat: { id: -1009, title: "Книжная полка" }, from: { id: 3 }, user_chat_id: 3 } });
check(r.calls.some((c) => c.method === "declineChatJoinRequest") && r.calls.some((c) => c.method === "sendMessage"), "заявка без подписки — отклонена с объяснением");

r = await send({ message: { message_id: 1, chat: { id: 1, type: "private" }, from: { id: 1 }, forward_origin: { type: "channel", chat: { id: -1009, title: "Книжная полка" } } } });
check(/-1009/.test(r.calls[0].body.text), "пересланный пост — бот показывает id канала");

calls = [];
const s = await worker.fetch(new Request("https://bot.example/setup?key=S"), env, ctx);
const html = await s.text();
check(s.status === 200 && !html.includes("❌"), "страница /setup — всё ✅");
check(calls.some((c) => c.method === "setWebhook" && c.body.url === "https://bot.example/tg"), "setup ставит webhook");
check(calls.some((c) => c.method === "setChatMenuButton" && c.body.menu_button.type === "commands"), "слева внизу — кнопка «Меню»");
check(calls.some((c) => c.method === "setMyCommands" && c.body.commands.length === 10), "10 команд в меню");
r = await send(msg(1, "/translations"));
check(/Мои переводы/.test(r.calls[0].body.text), "/translations — полка переводов");
r = await send(msg(1, "/catalog"));
check(kbAll(r.calls[0]).some((b) => b.web_app), "/catalog — кнопка каталога");
r = await send(msg(1, "/random"));
check(r.calls[0].method === "sendPhoto", "/random — карточка книги");
r = await send(msg(1, "/new"));
check(/Новинки/.test(r.calls[0].body.text) && cbOk(r.calls[0]), "/new — новинки");
r = await send(msg(1, "Царь Скорбь"));
check(r.calls[0].method === "sendPhoto" && /🏷 .*Хоррор/.test(r.calls[0].body.caption) && /Без цензуры/.test(r.calls[0].body.caption) && r.calls[0].body.caption.length <= 1024, "в карточке есть жанры и метка «Без цензуры»");
console.log("   подпись:", r.calls[0].body.caption.split("\n").slice(0, 7).join(" / "));
r = await send(msg(1, "/uncensored"));
check(/Без цензуры/.test(r.calls[0].body.text) && kbAll(r.calls[0]).some((b) => /Царь Скорбь/.test(b.text)), "/uncensored — полка «Без цензуры»");
r = await send(msg(3, "/genres"));
check(/подписчикам/.test(r.calls[0].body.text), "команда без подписки — экран подписки");

// вступления/выходы: 501 вступил в закрытый, но не в основной; 502 вышел из основного
const cm = (chat, uid, status) => ({ chat_member: { chat, from: { id: uid }, old_chat_member: { status: "left", user: { id: uid } }, new_chat_member: { status, user: { id: uid, is_bot: false } } } });
const MAINC = { id: -100111, type: "channel", username: "fantastica_perevody" }, PRIVC = { id: -1009, type: "channel", title: "Полка" };
await send(cm(PRIVC, 501, "member"));
await send(cm(PRIVC, 502, "member")); await send(cm(MAINC, 502, "member")); await send(cm(MAINC, 502, "left"));
await send(cm(PRIVC, 503, "member")); await send(cm(MAINC, 503, "member"));
// 24 часа на возврат: 601 отписался и вернулся, 602 отписался и не вернулся
r = await send(cm(MAINC, 601, "left"));
check(r.calls.some((c) => c.method === "sendMessage" && c.body.chat_id === 601 && /24 часов/.test(c.body.text)), "отписался от основного — предупреждение про 24 часа");
r = await send(cm(MAINC, 601, "left"));
check(!r.calls.some((c) => c.method === "sendMessage"), "повторное предупреждение не шлётся");
r = await send(cm(MAINC, 601, "member"));
check(r.calls.some((c) => c.method === "sendMessage" && c.body.chat_id === 601 && /сохранён/.test(c.body.text)), "вернулся — доступ сохранён");
r = await send(cm(MAINC, 602, "kicked"));
check(r.calls.some((c) => c.method === "sendMessage" && c.body.chat_id === 602), "602 предупреждён");
r = await send(cm(MAINC, 3, "left"));
check(!r.calls.some((c) => c.method === "sendMessage"), "кого нет на полке — не предупреждаем");
async function sweep() { calls = []; await worker.scheduled({}, env, ctx); await Promise.all(pending.splice(0)); return calls.filter((c) => c.method !== "getChatMember"); }
let sw = await sweep();
check(!sw.some((c) => c.method === "banChatMember"), "до истечения 24 часов никого не убирает");
sq.prepare("UPDATE grace SET until = 0").run();
sw = await sweep();
check(sw.some((c) => c.method === "banChatMember" && c.body.user_id === 602) && sw.some((c) => c.method === "unbanChatMember" && c.body.user_id === 602 && c.body.only_if_banned), "через 24 часа убран с полки без вечного бана");
const lost = sw.find((c) => c.method === "sendMessage" && c.body.chat_id === 602);
check(lost && /всегда можете вернуться/.test(lost.body.text) && lost.body.reply_markup.inline_keyboard.length === 2, "сообщение «доступ закрыт, можно вернуться» с двумя кнопками");
console.log("   |", lost.body.text.replace(/\n+/g, " / "));
sw = await sweep();
check(!sw.some((c) => c.method === "banChatMember"), "повторно не убирает");
// 501 и 502 попали на полку без основного канала ещё до проверки — аудит в кроне даёт им 24 часа
sq.prepare("DELETE FROM grace").run();
SUBS["-1009"].push(501, 701);
sq.prepare("INSERT OR REPLACE INTO members (id, m, p, upd) VALUES (701, NULL, 1, '2000-01-01'), (501, 0, 1, '2000-01-01')").run();
sw = await sweep();
const warned = sw.filter((c) => c.method === "sendMessage" && /не подписаны на основной/.test(c.body.text)).map((c) => c.body.chat_id).sort();
check(warned.includes(501) && warned.includes(701), "аудит: известные с полки без основного канала получили 24 часа");
sq.prepare("UPDATE grace SET until = 0").run();
sw = await sweep();
check([501, 701].every((u) => sw.some((c) => c.method === "banChatMember" && c.body.user_id === u)), "аудит: через 24 часа убраны");
check(sw.filter((c) => !["sendMessage"].includes(c.method)).length <= 50, "в лимите запросов Cloudflare");
// новый человек вступил на полку в обход заявки, без основного канала
SUBS["-1009"].push(801);
r = await send(cm(PRIVC, 801, "member"));
check(r.calls.some((c) => c.method === "sendMessage" && c.body.chat_id === 801 && /24 часов/.test(c.body.text)), "вступил на полку без основного — 24 часа");
// импорт из программы сверки
let ir = await worker.fetch(new Request("https://bot.example/import", { method: "POST", headers: { "x-booknix-key": "bad" }, body: "{}" }), env, ctx);
check(ir.status === 403, "/import — с неверным ключом отказ");
SUBS["-1009"].push(901, 902);
ir = await worker.fetch(new Request("https://bot.example/import", { method: "POST", headers: { "x-booknix-key": "S" }, body: JSON.stringify({ ids: [901, 902, 1, "x"] }) }), env, ctx);
const ij = await ir.json();
check(ij.ok && ij.received === 3, "/import — принял список");
sq.prepare("DELETE FROM grace").run();
let warned2 = [];
for (let k = 0; k < 4; k++) { const w = await sweep(); warned2.push(...w.filter((c) => c.method === "sendMessage").map((c) => c.body.chat_id)); }
check(warned2.includes(901) && warned2.includes(902) && !warned2.includes(1), "после импорта: 24 часа только тем, кто реально не в основном канале");
r = await send(msg(1, "/popular"));
check(/Популярное/.test(r.calls[0].body.text) && /30 дней/.test(r.calls[0].body.text) && cbOk(r.calls[0]), "/popular — книги, которые чаще открывают");
console.log("   |", r.calls[0].body.text.split("\n").slice(0, 6).join(" / "));
r = await send(msg(1, "/stats"));
const stt = r.calls.find((c) => c.method === "sendMessage");
check(stt && /Статистика бота/.test(stt.body.text) && /Всего пользователей: 3/.test(stt.body.text) && /Книжная полка: 250/.test(stt.body.text) && /Основной канал: 4200/.test(stt.body.text) && /не подписаны на основной: \d+<\/b>/.test(stt.body.text) && /Частые запросы/.test(stt.body.text) && /Чаще открывают/.test(stt.body.text), "/stats — владельцу статистика");
console.log(stt.body.text.split("\n").slice(0, 30).map((x) => "   | " + x).join("\n"));
r = await send(msg(2, "/stats"));
check(!/Статистика/.test(r.calls[0].body.text), "/stats — другим не показывается");
r = await send(cb(1, "stats"));
check(r.calls.some((c) => c.method === "editMessageText" && /Статистика/.test(c.body.text)), "кнопка «Обновить» статистику");
console.log(fails ? `\nОШИБОК: ${fails}` : "\nВсё в порядке");
process.exit(fails ? 1 : 0);
