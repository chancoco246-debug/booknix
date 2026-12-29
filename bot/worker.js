/*
 * Booknix — Telegram-бот (Cloudflare Worker).
 *
 * Каталог берётся с сайта: https://booknix.net/bot.json (его собирает tools/build.py),
 * поэтому «обнови сайт» обновляет и бота.
 *
 * Переменные окружения (Cloudflare → Worker → Settings → Variables and Secrets):
 *   BOT_TOKEN           секрет: ключ бота от @BotFather
 *   WEBHOOK_SECRET      секрет: любая длинная случайная строка (защищает адрес бота)
 *   PRIVATE_CHANNEL_ID  секрет: id закрытого канала, вида -1001234567890
 *   PRIVATE_INVITE      секрет: ссылка-приглашение в закрытый канал «с заявками»
 *   SITE, MAIN_CHANNEL  заданы в wrangler.toml
 *   DB                  база Cloudflare D1 для статистики (wrangler.toml); без неё бот работает, но не считает
 *
 * Статистика: команда /stats — отвечает только владельцу основного или закрытого канала.
 * Хранится только числовой id пользователя, даты первого и последнего визита и общие счётчики.
 *
 * Подключение: открыть в браузере https://<адрес воркера>/setup?key=<WEBHOOK_SECRET>
 */

const PAGE = 8;            // книг на странице списка
const GENRES_PAGE = 16;    // жанров на странице
const DATA_TTL = 300 * 1000;

const SHELVES = {
  translation: "Мои переводы",
  wait: "Лист ожидания",
  rec: "Рекомендации",
  uncensored: "Без цензуры",
};
const BADGE = {
  translation: "📚 Мой перевод",
  wait: "⏳ Лист ожидания",
  rec: "⭐ Рекомендация",
};
const MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
  "сентября", "октября", "ноября", "декабря"];

/* ---------------- утилиты ---------------- */

const esc = (s) => String(s ?? "").replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
const norm = (s) => String(s ?? "").toLowerCase().replace(/ё/g, "е").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const cut = (s, n) => (s.length <= n ? s : s.slice(0, n - 1).replace(/[\s,.;:—-]+\S*$/, "") + "…");
function h36(s) { // короткий стабильный ключ для callback_data
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193); }
  return (h >>> 0).toString(36);
}
function fmtDate(v) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || "");
  return m ? `${+m[3]} ${MONTHS[+m[2] - 1]} ${m[1]}` : v || "";
}
function plural(n, a, b, c) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return a;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return b;
  return c;
}
const books = (n) => `${n} ${plural(n, "книга", "книги", "книг")}`;

/* ---------------- данные с сайта ---------------- */

let DATA = null, DATA_AT = 0;
async function data(env) {
  if (DATA && Date.now() - DATA_AT < DATA_TTL) return DATA;
  try {
    const r = await fetch(`${env.SITE}/bot.json`, { cf: { cacheTtl: 120 } });
    if (!r.ok) throw new Error(`bot.json ${r.status}`);
    const d = await r.json();
    d.byKey = {};
    d.seriesByKey = {};
    for (const b of d.books) {
      b.k = h36(b.id);
      d.byKey[b.k] = b;
      b.hay = norm([b.t, b.a, b.o, b.oa, b.ser, (b.g || []).join(" ")].join(" "));
      b.tn = norm(b.t);
      if (b.ser) {
        const sk = h36(norm(b.ser));
        (d.seriesByKey[sk] = d.seriesByKey[sk] || { name: b.ser, list: [] }).list.push(b);
      }
    }
    for (const s of Object.values(d.seriesByKey)) {
      s.list.sort((x, y) => (parseFloat(x.sn) || 999) - (parseFloat(y.sn) || 999));
    }
    DATA = d;
    DATA_AT = Date.now();
  } catch (e) {
    if (!DATA) throw e; // старые данные лучше, чем никаких
  }
  return DATA;
}

/* ---------------- Telegram API ---------------- */

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const j = await r.json().catch(() => ({ ok: false, description: `HTTP ${r.status}` }));
  if (!j.ok) console.log(`tg ${method} failed: ${j.description}`);
  return j;
}

const IN = ["creator", "administrator", "member"];
async function isMember(env, chat, userId) {
  if (!chat) return false;
  const r = await tg(env, "getChatMember", { chat_id: chat, user_id: userId });
  if (!r.ok) return false;
  const m = r.result;
  return IN.includes(m.status) || (m.status === "restricted" && m.is_member);
}
async function access(env, userId) {
  const [main, priv] = await Promise.all([
    isMember(env, env.MAIN_CHANNEL, userId),
    isMember(env, env.PRIVATE_CHANNEL_ID, userId),
  ]);
  await seen(env, userId, main && priv, main, priv);
  return { main, priv, ok: main && priv };
}

/* ---------------- статистика (Cloudflare D1) ---------------- */

const day = (shift = 0) => new Date(Date.now() - shift * 864e5).toLocaleDateString("en-CA", { timeZone: "Europe/Lisbon" });
let dbReady = null;
function db(env) {
  if (!env.DB) return null;
  if (!dbReady) {
    dbReady = env.DB.batch([
      env.DB.prepare("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, first TEXT NOT NULL, last TEXT NOT NULL, ok INTEGER NOT NULL DEFAULT 0)"),
      env.DB.prepare("CREATE TABLE IF NOT EXISTS events (day TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, kind, key))"),
      // кто на каком канале — по всем, о ком бот что-то знает (пользователи бота, заявки, вступления и выходы)
      env.DB.prepare("CREATE TABLE IF NOT EXISTS members (id INTEGER PRIMARY KEY, m INTEGER, p INTEGER, upd TEXT NOT NULL)"),
      // отписался от основного, но остался на Книжной полке: до какого момента (мс) у него есть время вернуться
      env.DB.prepare("CREATE TABLE IF NOT EXISTS grace (id INTEGER PRIMARY KEY, until INTEGER NOT NULL)"),
    ]).catch((e) => { dbReady = null; throw e; });
  }
  return dbReady.then(() => env.DB);
}
async function seen(env, uid, ok, main, priv) {
  try {
    const D = await db(env);
    if (!D) return;
    const t = day();
    await D.prepare("INSERT INTO users (id, first, last, ok) VALUES (?1, ?2, ?2, ?3) ON CONFLICT(id) DO UPDATE SET last = ?2, ok = ?3 WHERE last <> ?2 OR ok <> ?3")
      .bind(uid, t, ok ? 1 : 0).run();
    await member(env, uid, { m: main, p: priv });
  } catch (e) { console.log("stats seen", e && e.message); }
}
// запомнить, подписан ли человек на основной (m) и/или закрытый (p) канал; undefined — не трогать
async function member(env, uid, { m, p }) {
  try {
    const D = await db(env);
    if (!D) return;
    const v = (x) => (x === undefined ? null : x ? 1 : 0);
    await D.prepare("INSERT INTO members (id, m, p, upd) VALUES (?1, ?2, ?3, ?4) ON CONFLICT(id) DO UPDATE SET m = COALESCE(?2, m), p = COALESCE(?3, p), upd = ?4 WHERE COALESCE(?2, m) IS NOT m OR COALESCE(?3, p) IS NOT p")
      .bind(uid, v(m), v(p), day()).run();
  } catch (e) { console.log("stats member", e && e.message); }
}
async function track(env, kind, key = "") {
  try {
    const D = await db(env);
    if (!D) return;
    await D.prepare("INSERT INTO events (day, kind, key, n) VALUES (?1, ?2, ?3, 1) ON CONFLICT(day, kind, key) DO UPDATE SET n = n + 1")
      .bind(day(), kind, String(key).slice(0, 60)).run();
  } catch (e) { console.log("stats track", e && e.message); }
}
async function isOwner(env, uid) {
  for (const chat of [env.MAIN_CHANNEL, env.PRIVATE_CHANNEL_ID]) {
    if (!chat) continue;
    const r = await tg(env, "getChatMember", { chat_id: chat, user_id: uid });
    if (r.ok && r.result.status === "creator") return true;
  }
  return false;
}
async function statsScreen(env, d) {
  const D = await db(env).catch(() => null);
  if (!D) return { text: "📊 Статистика пока не подключена: у бота нет базы данных.", kb: [[menuBtn]] };
  const t0 = day(), t7 = day(6), t30 = day(29);
  const one = (sql, ...a) => D.prepare(sql).bind(...a).first();
  const cnt = (chat) => (chat ? tg(env, "getChatMemberCount", { chat_id: chat }).then((r) => (r.ok ? r.result : null)).catch(() => null) : null);
  const [all, act, nw, ev, srch, bk, mem, cMain, cPriv] = await Promise.all([
    one("SELECT COUNT(*) AS n, SUM(ok) AS ok FROM users"),
    one("SELECT SUM(last >= ?1) AS d1, SUM(last >= ?2) AS d7, SUM(last >= ?3) AS d30 FROM users", t0, t7, t30),
    one("SELECT SUM(first >= ?1) AS d1, SUM(first >= ?2) AS d7, SUM(first >= ?3) AS d30 FROM users", t0, t7, t30),
    D.prepare("SELECT kind, key, SUM(n) AS n FROM events WHERE day >= ?1 AND kind IN ('join', 'inline', 'card', 'catalog', 'grace') GROUP BY kind, key").bind(t30).all(),
    D.prepare("SELECT key, SUM(n) AS n FROM events WHERE day >= ?1 AND kind = 'search' GROUP BY key ORDER BY n DESC LIMIT 10").bind(t30).all(),
    D.prepare("SELECT key, SUM(n) AS n FROM events WHERE day >= ?1 AND kind = 'book' GROUP BY key ORDER BY n DESC LIMIT 10").bind(t30).all(),
    one("SELECT COUNT(*) AS known, SUM(p = 1) AS p, SUM(p = 1 AND m = 0) AS ponly, SUM(m = 1 AND p = 0) AS monly, SUM(m = 1 AND p = 1) AS both FROM members WHERE 1 = ?1", 1),
    cnt(env.MAIN_CHANNEL),
    cnt(env.PRIVATE_CHANNEL_ID),
  ]);
  const e = {};
  for (const r of ev.results || []) e[r.kind + ":" + r.key] = r.n;
  const n = (x) => x || 0;
  const byId = {};
  for (const b of d.books) byId[b.id] = b;
  const lines = [
    "<b>📊 Статистика бота</b>",
    "",
    `<b>Всего пользователей: ${n(all && all.n)}</b>`,
    `├ с доступом (оба канала): ${n(all && all.ok)}`,
    `└ без доступа (экран подписки): ${n(all && all.n) - n(all && all.ok)}`,
    "",
    "<b>📢 Каналы</b>",
    `Основной канал: ${cMain == null ? "—" : cMain} подписчиков`,
    `Книжная полка: ${cPriv == null ? "—" : cPriv} подписчиков`,
    `├ из них известно боту: ${n(mem && mem.p)}`,
    `└ из известных <b>не подписаны на основной: ${n(mem && mem.ponly)}</b>`,
    "",
    "<b>Активные</b> (заходили)",
    `сегодня ${n(act && act.d1)} · 7 дней ${n(act && act.d7)} · 30 дней ${n(act && act.d30)}`,
    "<b>Новые</b>",
    `сегодня ${n(nw && nw.d1)} · 7 дней ${n(nw && nw.d7)} · 30 дней ${n(nw && nw.d30)}`,
    "",
    "<b>За 30 дней</b>",
    `открыто карточек книг: ${n(e["card:"])}`,
    `inline-поисков в других чатах: ${n(e["inline:"])}`,
    `заявки в закрытый канал: одобрено ${n(e["join:ok"])}, отклонено ${n(e["join:no"])}`,
    `отписались от основного: ${n(e["grace:warn"])}, вернулись за 24 ч: ${n(e["grace:back"])}, убраны с полки: ${n(e["grace:removed"])}`,
  ];
  if ((srch.results || []).length) {
    lines.push("", "<b>🔎 Частые запросы</b> (30 дней)");
    srch.results.forEach((r, i) => lines.push(`${i + 1}. ${esc(r.key)} — ${r.n}`));
  }
  if ((bk.results || []).length) {
    lines.push("", "<b>📖 Чаще открывают</b> (30 дней)");
    bk.results.forEach((r, i) => { const b = byId[r.key]; lines.push(`${i + 1}. ${esc(b ? b.t : r.key)} — ${r.n}`); });
  }
  lines.push("", "<i>Telegram не даёт боту список подписчиков, поэтому «не подписаны на основной» считается только по тем, о ком бот знает: кто пользовался ботом, подавал заявку или вступал и выходил из каналов после подключения бота.</i>");
  lines.push("", `<i>Даты по времени Лиссабона. Обновлено ${new Date().toLocaleString("ru-RU", { timeZone: "Europe/Lisbon", dateStyle: "short", timeStyle: "short" })}</i>`);
  return { text: lines.join("\n"), kb: [[{ text: "🔄 Обновить", callback_data: "stats" }], [menuBtn]] };
}

/* ---------------- экраны ---------------- */

const menuBtn = { text: "« Меню", callback_data: "m" };

function gateScreen(env, d, acc) {
  const ch = d.channel || {};
  const rows = [];
  if (!acc.main) rows.push([{ text: `📢 Подписаться: ${cut(ch.name || "основной канал", 40)}`, url: ch.url }]);
  if (!acc.priv && env.PRIVATE_INVITE) rows.push([{ text: "🔒 Вступить в закрытый канал", url: env.PRIVATE_INVITE }]);
  rows.push([{ text: "✅ Я подписался — проверить", callback_data: "chk" }]);
  let text = "<b>Бот доступен подписчикам каналов</b>\n\n";
  if (!acc.main && !acc.priv) text += "Подпишитесь на основной канал и вступите в закрытый, затем нажмите «Проверить».";
  else if (!acc.main) text += "Осталось подписаться на основной канал — затем нажмите «Проверить».";
  else text += "Осталось вступить в закрытый канал: отправьте заявку по кнопке ниже — она одобрится автоматически. Затем нажмите «Проверить».";
  if (!acc.main && !acc.priv) text += "\n\nЗаявка в закрытый канал одобряется автоматически, если вы подписаны на основной.";
  return { text, kb: rows };
}

function menuScreen(env, d) {
  const rows = [];
  let pair = [];
  (d.buttons || []).forEach((b, i) => {
    let btn;
    if (b.action === "catalog") btn = { text: b.label, web_app: { url: `${env.SITE}/` } };
    else if (b.action === "link") {
      if (!/^https:\/\//.test(b.arg || "")) return;
      btn = { text: b.label, url: b.arg };
    } else btn = { text: b.label, callback_data: `b:${i}` };
    const short = [...b.label].length <= 18;
    if (short) {
      pair.push(btn);
      if (pair.length === 2) { rows.push(pair); pair = []; }
    } else {
      if (pair.length) { rows.push(pair); pair = []; }
      rows.push([btn]);
    }
  });
  if (pair.length) rows.push(pair);
  const text = `${esc(d.welcome || "Каталог книг канала.")}\n\n<i>Напишите название, автора, цикл или жанр — я найду книги.</i>`;
  return { text, kb: rows };
}

function listScreen(title, list, page, cb, extra) {
  const pages = Math.max(1, Math.ceil(list.length / PAGE));
  page = Math.min(Math.max(0, page), pages - 1);
  const slice = list.slice(page * PAGE, page * PAGE + PAGE);
  // Telegram не умеет переносить текст на кнопках: полное название с автором — в тексте сообщения
  // (там длинные названия спокойно переносятся на 2 строки), на кнопке — номер и название
  const n0 = page * PAGE;
  const rows = slice.map((b, i) => [{ text: cut(`${n0 + i + 1}. ${b.t}`, 64), callback_data: `k:${b.k}` }]);
  const lines = slice.map((b, i) => `${n0 + i + 1}. <b>${esc(b.t)}</b> — ${esc(b.a)}${b.ty === "wait" && b.eta ? ` · ≈${esc(fmtDate(b.eta))}` : ""}`);
  if (pages > 1) {
    rows.push([
      page > 0 ? { text: "‹ Назад", callback_data: `${cb}:${page - 1}` } : { text: " ", callback_data: "noop" },
      { text: `${page + 1} / ${pages}`, callback_data: "noop" },
      page < pages - 1 ? { text: "Дальше ›", callback_data: `${cb}:${page + 1}` } : { text: " ", callback_data: "noop" },
    ]);
  }
  if (extra) rows.push(...extra);
  rows.push([menuBtn]);
  let text = `<b>${esc(title)}</b> — ${books(list.length)}\n\n${lines.join("\n")}`;
  if (!list.length) text = `<b>${esc(title)}</b>\n\nПока пусто.`;
  return { text, kb: rows };
}

function shelfList(d, shelf) {
  const l = d.books.filter((b) => shelf === "uncensored" ? b.u : b.ty === shelf);
  if (shelf === "wait") l.sort((a, b) => (a.eta || "9999") < (b.eta || "9999") ? -1 : 1);
  return l;
}

function genresScreen(d, page) {
  const g = d.genres || [];
  const pages = Math.max(1, Math.ceil(g.length / GENRES_PAGE));
  page = Math.min(Math.max(0, page), pages - 1);
  const slice = g.slice(page * GENRES_PAGE, page * GENRES_PAGE + GENRES_PAGE);
  const rows = [];
  for (let i = 0; i < slice.length; i += 2) {
    rows.push(slice.slice(i, i + 2).map((x, j) => ({
      text: `${x.name} · ${x.n}`,
      callback_data: `g:${page * GENRES_PAGE + i + j}:0`,
    })));
  }
  if (pages > 1) {
    rows.push([
      page > 0 ? { text: "‹ Назад", callback_data: `G:${page - 1}` } : { text: " ", callback_data: "noop" },
      { text: `${page + 1} / ${pages}`, callback_data: "noop" },
      page < pages - 1 ? { text: "Дальше ›", callback_data: `G:${page + 1}` } : { text: " ", callback_data: "noop" },
    ]);
  }
  rows.push([menuBtn]);
  return { text: `<b>Жанры</b> — ${g.length}`, kb: rows };
}

function genreBooks(d, gi) {
  const g = (d.genres || [])[gi];
  if (!g) return null;
  return { name: g.name, list: d.books.filter((b) => b.ty !== "wait" && (b.g || []).includes(g.name)) };
}

function caption(env, b) {
  const lines = [`<b>${esc(b.t)}</b>`, esc(b.a) + (b.y ? ` · ${esc(b.y)}` : "")];
  if (b.o || b.oa) lines.push(`<i>Оригинал: ${esc([b.o, b.oa].filter(Boolean).join(" · "))}</i>`);
  let badge = BADGE[b.ty] || "";
  if (b.ty === "wait" && b.eta) badge += ` — выход перевода ≈ ${fmtDate(b.eta)}`;
  lines.push(badge);
  if (b.ser) lines.push(`Цикл «${esc(b.ser)}»${b.sn ? `, книга ${esc(b.sn)}` : ""}`);
  if (b.u) lines.push("🔓 Без цензуры");
  if (b.g && b.g.length) lines.push(`🏷 ${esc(b.g.join(" · "))}`);
  let text = lines.join("\n");
  const room = 1000 - text.length;
  if (b.ann && room > 80) text += `\n\n${esc(cut(b.ann, room - 4))}`;
  return text;
}

function cardKb(env, d, b) {
  const rows = [];
  if (b.p) rows.push([{ text: b.ty === "translation" ? "📖 Пост с переводом в канале" : "📖 Пост в канале", url: b.p }]);
  rows.push([{ text: "🌐 Открыть на сайте", web_app: { url: `${env.SITE}/knigi/${b.id}/` } }]);
  const s = b.ser && d.seriesByKey[h36(norm(b.ser))];
  if (s && s.list.length > 1) rows.push([{ text: `📚 Все книги цикла (${s.list.length})`, callback_data: `S:${h36(norm(b.ser))}` }]);
  rows.push([menuBtn]);
  return rows;
}

function search(d, q) {
  const words = norm(q).split(" ").filter((w) => w.length > 0);
  if (!words.length) return [];
  const nq = words.join(" ");
  const res = [];
  for (const b of d.books) {
    if (!words.every((w) => b.hay.includes(w))) continue;
    let score = 3;
    if (b.tn === nq) score = 0;
    else if (b.tn.startsWith(nq)) score = 1;
    else if (b.tn.includes(nq)) score = 2;
    res.push([score, b]);
  }
  res.sort((a, b) => a[0] - b[0]);
  return res.map((x) => x[1]);
}

/* ---------------- отправка экранов ---------------- */

async function show(env, chatId, screen, editMsg) {
  const body = {
    chat_id: chatId,
    text: screen.text,
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: screen.kb },
    link_preview_options: { is_disabled: true },
  };
  if (editMsg && editMsg.text !== undefined) {
    const r = await tg(env, "editMessageText", { ...body, message_id: editMsg.message_id });
    if (r.ok || /not modified/.test(r.description || "")) return;
  }
  await tg(env, "sendMessage", body);
}

async function sendCard(env, d, chatId, b) {
  await Promise.all([track(env, "card"), track(env, "book", b.id)]);
  const body = {
    chat_id: chatId,
    caption: caption(env, b),
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: cardKb(env, d, b) },
  };
  const r = b.img ? await tg(env, "sendPhoto", { ...body, photo: b.img }) : { ok: false };
  if (!r.ok) {
    await tg(env, "sendMessage", {
      chat_id: chatId, text: body.caption, parse_mode: "HTML",
      reply_markup: body.reply_markup, link_preview_options: { is_disabled: true },
    });
  }
}

/* популярное: книги, которые чаще открывали в боте (карточки — из поиска, полок, inline) за 30 дней */
async function popularList(env, d, n) {
  const D = await db(env).catch(() => null);
  if (!D) return [];
  const r = await D.prepare("SELECT key, SUM(n) AS n FROM events WHERE day >= ?1 AND kind IN ('book', 'pick') GROUP BY key ORDER BY n DESC LIMIT ?2")
    .bind(day(29), n).all().catch(() => ({ results: [] }));
  const byId = {};
  for (const b of d.books) byId[b.id] = b;
  return (r.results || []).map((x) => byId[x.key]).filter(Boolean);
}
async function popularScreen(env, d, n, page, cb, label = "Популярное") {
  const l = await popularList(env, d, n);
  if (l.length < 3) {
    return { text: `<b>${esc(label)}</b>\n\nПока мало данных — список соберётся, когда читатели начнут открывать книги в боте. А пока загляните в новинки.`,
      kb: [[{ text: "🔥 Новинки", callback_data: "n:-1" }], [menuBtn]] };
  }
  const sc = listScreen(label, l, page, cb);
  sc.text = sc.text.replace("\n\n", "\n<i>Чаще всего открывают в боте за последние 30 дней</i>\n\n");
  return sc;
}

async function runButton(env, d, chatId, i, msg) {
  const b = (d.buttons || [])[i];
  if (!b) return show(env, chatId, menuScreen(env, d), msg);
  switch (b.action) {
    case "shelf": {
      const l = shelfList(d, b.arg);
      return show(env, chatId, listScreen(SHELVES[b.arg] || b.label, l, 0, `s:${b.arg}`), msg);
    }
    case "genre": {
      const gi = (d.genres || []).findIndex((g) => g.name === b.arg);
      const gb = gi >= 0 ? genreBooks(d, gi) : null;
      if (!gb) return show(env, chatId, { text: "Такого жанра сейчас нет.", kb: [[menuBtn]] }, msg);
      return show(env, chatId, listScreen(gb.name, gb.list, 0, `g:${gi}`), msg);
    }
    case "genres":
      return show(env, chatId, genresScreen(d, 0), msg);
    case "new": {
      const n = Math.min(Math.max(parseInt(b.arg, 10) || 12, 1), 40);
      const l = d.books.filter((x) => x.ty !== "wait").slice(0, n);
      return show(env, chatId, listScreen(b.label.replace(/^\W+\s*/u, "") || "Новинки", l, 0, `n:${i}`), msg);
    }
    case "random": {
      const pool = d.books.filter((x) => x.ty !== "wait");
      const r = pool[Math.floor(Math.random() * pool.length)];
      if (r) return sendCard(env, d, chatId, r);
      return;
    }
    case "popular": {
      const n = Math.min(Math.max(parseInt(b.arg, 10) || 20, 3), 40);
      return show(env, chatId, await popularScreen(env, d, n, 0, `P:${i}`, b.label.replace(/^\W+\s*/u, "") || "Популярное"), msg);
    }
    case "text":
      return show(env, chatId, { text: esc(b.arg || ""), kb: [[menuBtn]] }, msg);
    default:
      return show(env, chatId, menuScreen(env, d), msg);
  }
}

/* команды из кнопки «Меню» слева от поля ввода */
const COMMANDS = [
  ["start", "Главное меню"],
  ["catalog", "Открыть каталог"],
  ["translations", "Мои переводы"],
  ["wait", "Скоро выйдут"],
  ["rec", "Рекомендации"],
  ["uncensored", "Без цензуры"],
  ["new", "Новинки"],
  ["popular", "Популярное"],
  ["genres", "Жанры"],
  ["random", "Случайная книга"],
];
async function runCommand(env, d, chatId, cmd) {
  if (cmd === "stats" && await isOwner(env, chatId)) return show(env, chatId, await statsScreen(env, d));
  const shelf = { translations: "translation", wait: "wait", rec: "rec", uncensored: "uncensored" }[cmd];
  if (shelf) return show(env, chatId, listScreen(SHELVES[shelf], shelfList(d, shelf), 0, `s:${shelf}`));
  if (cmd === "catalog") {
    return show(env, chatId, {
      text: "<b>Каталог Booknix</b>\n\nВсе книги с обложками, поиском и жанрами — прямо в Telegram.",
      kb: [[{ text: "📖 Открыть каталог", web_app: { url: `${env.SITE}/` } }], [menuBtn]],
    });
  }
  if (cmd === "new") return show(env, chatId, listScreen("Новинки", d.books.filter((x) => x.ty !== "wait").slice(0, 12), 0, "n:-1"));
  if (cmd === "genres") return show(env, chatId, genresScreen(d, 0));
  if (cmd === "popular") return show(env, chatId, await popularScreen(env, d, 20, 0, "P:-1"));
  if (cmd === "random") {
    const pool = d.books.filter((x) => x.ty !== "wait");
    const r = pool[Math.floor(Math.random() * pool.length)];
    if (r) return sendCard(env, d, chatId, r);
  }
  return show(env, chatId, menuScreen(env, d));
}

/* ---------------- обработчики обновлений ---------------- */

async function onMessage(env, m) {
  if (m.chat.type !== "private") return;
  const d = await data(env);

  // помощник для настройки: переслать сюда пост из канала — бот покажет id канала
  const fo = m.forward_origin;
  if (fo && fo.type === "channel") {
    return tg(env, "sendMessage", {
      chat_id: m.chat.id, parse_mode: "HTML",
      text: `ID канала «${esc(fo.chat.title)}»: <code>${fo.chat.id}</code>`,
    });
  }

  const acc = await access(env, m.from.id);
  if (!acc.ok) return show(env, m.chat.id, gateScreen(env, d, acc));

  const text = (m.text || "").trim();
  if (!text) return show(env, m.chat.id, menuScreen(env, d));
  if (text.startsWith("/")) return runCommand(env, d, m.chat.id, text.slice(1).split(/[\s@]/)[0].toLowerCase());

  const res = search(d, text);
  await track(env, "search", norm(text));
  if (res.length === 1) return sendCard(env, d, m.chat.id, res[0]);
  if (!res.length) {
    return show(env, m.chat.id, {
      text: `По запросу «${esc(cut(text, 60))}» ничего не нашлось.\n\nПопробуйте часть названия, фамилию автора, цикл или жанр.`,
      kb: [[menuBtn]],
    });
  }
  // поиск без листания (запрос не помещается в callback_data): до 24 книг одним списком
  const scr = {
    text: `<b>Поиск: «${esc(cut(text, 40))}»</b> — ${books(res.length)}` + (res.length > 24 ? "\n<i>Показаны первые 24 — уточните запрос.</i>" : ""),
    kb: res.slice(0, 24).map((b) => [{ text: cut(`${b.t} — ${b.a}`, 60), callback_data: `k:${b.k}` }]),
  };
  scr.kb.push([menuBtn]);
  return show(env, m.chat.id, scr);
}

async function onCallback(env, q) {
  const chatId = q.message ? q.message.chat.id : q.from.id;
  const data_ = q.data || "";
  const d = await data(env);

  if (data_ === "noop") return tg(env, "answerCallbackQuery", { callback_query_id: q.id });

  const acc = await access(env, q.from.id);
  if (!acc.ok) {
    await tg(env, "answerCallbackQuery", {
      callback_query_id: q.id,
      text: data_ === "chk" ? "Подписка пока не найдена. Проверьте оба канала." : "Сначала подпишитесь на каналы",
      show_alert: data_ === "chk",
    });
    return show(env, chatId, gateScreen(env, d, acc), q.message);
  }
  await tg(env, "answerCallbackQuery", { callback_query_id: q.id, text: data_ === "chk" ? "Готово! Доступ открыт ✅" : undefined });

  const [kind, a, b] = data_.split(":");
  if (kind === "stats" && await isOwner(env, q.from.id)) return show(env, chatId, await statsScreen(env, d), q.message);
  switch (kind) {
    case "chk":
    case "m":
      return show(env, chatId, menuScreen(env, d), q.message);
    case "b":
      return runButton(env, d, chatId, +a, q.message);
    case "s":
      return show(env, chatId, listScreen(SHELVES[a] || "Полка", shelfList(d, a), +b || 0, `s:${a}`), q.message);
    case "G":
      return show(env, chatId, genresScreen(d, +a || 0), q.message);
    case "g": {
      const gb = genreBooks(d, +a);
      if (!gb) return show(env, chatId, genresScreen(d, 0), q.message);
      return show(env, chatId, listScreen(gb.name, gb.list, +b || 0, `g:${a}`, [[{ text: "🗂 Все жанры", callback_data: "G:0" }]]), q.message);
    }
    case "n": {
      const btn = (d.buttons || [])[+a];
      const n = Math.min(Math.max(parseInt(btn && btn.arg, 10) || 12, 1), 40);
      const l = d.books.filter((x) => x.ty !== "wait").slice(0, n);
      return show(env, chatId, listScreen((btn && btn.label.replace(/^\W+\s*/u, "")) || "Новинки", l, +b || 0, `n:${a}`), q.message);
    }
    case "P": {
      const btn = (d.buttons || [])[+a];
      const n = Math.min(Math.max(parseInt(btn && btn.arg, 10) || 20, 3), 40);
      return show(env, chatId, await popularScreen(env, d, n, +b || 0, `P:${a}`, (btn && btn.label.replace(/^\W+\s*/u, "")) || "Популярное"), q.message);
    }
    case "k": {
      const book = d.byKey[a];
      if (!book) return show(env, chatId, { text: "Эта книга больше не в каталоге.", kb: [[menuBtn]] });
      return sendCard(env, d, chatId, book);
    }
    case "S": {
      const s = d.seriesByKey[a];
      if (!s) return show(env, chatId, menuScreen(env, d));
      return show(env, chatId, listScreen(`Цикл «${s.name}»`, s.list, 0, `S:${a}`));
    }
    default:
      return show(env, chatId, menuScreen(env, d), q.message);
  }
}

async function onInline(env, q) {
  const d = await data(env);
  const acc = await access(env, q.from.id);
  if (!acc.ok) {
    return tg(env, "answerInlineQuery", {
      inline_query_id: q.id, results: [], cache_time: 0, is_personal: true,
      button: { text: "🔒 Подпишитесь на каналы, чтобы искать", start_parameter: "subscribe" },
    });
  }
  const query = (q.query || "").trim();
  if (query) await track(env, "inline");
  const list = (query ? search(d, query) : d.books.filter((b) => b.ty !== "wait")).slice(0, 30);
  const results = list.map((b) => {
    const page = `${env.SITE}/knigi/${b.id}/`;
    let text = `<b>${esc(b.t)}</b>\n${esc(b.a)}${b.y ? ` · ${esc(b.y)}` : ""}\n${BADGE[b.ty] || ""}${b.ty === "wait" && b.eta ? ` — ≈ ${fmtDate(b.eta)}` : ""}`;
    if (b.ann) text += `\n\n${esc(cut(b.ann, 400))}`;
    const kb = [];
    if (b.p) kb.push([{ text: "📖 Пост в канале", url: b.p }]);
    kb.push([{ text: "🌐 На сайте", url: page }]);
    return {
      type: "article",
      id: b.k,
      title: b.t,
      description: `${b.a}${b.y ? ` · ${b.y}` : ""} — ${(BADGE[b.ty] || "").replace(/^\S+\s/, "")}`,
      thumbnail_url: b.th || undefined,
      thumbnail_width: 160,
      thumbnail_height: 240,
      input_message_content: {
        message_text: text,
        parse_mode: "HTML",
        link_preview_options: { url: page, prefer_large_media: true, show_above_text: false },
      },
      reply_markup: { inline_keyboard: kb },
    };
  });
  return tg(env, "answerInlineQuery", {
    inline_query_id: q.id, results, cache_time: 60, is_personal: true,
    button: { text: "📚 Открыть бота", start_parameter: "menu" },
  });
}

/* вступления и выходы в каналах (бот — администратор, Telegram сообщает об этом сам) */
async function onChatMember(env, u) {
  const id = String(u.chat.id), uname = u.chat.username ? "@" + u.chat.username.toLowerCase() : "";
  const isMain = uname && uname === String(env.MAIN_CHANNEL).toLowerCase();
  const isPriv = id === String(env.PRIVATE_CHANNEL_ID);
  if ((!isMain && !isPriv) || !u.new_chat_member || !u.new_chat_member.user || u.new_chat_member.user.is_bot) return;
  const m = u.new_chat_member;
  const inside = IN.includes(m.status) || (m.status === "restricted" && m.is_member);
  if (isMain) {
    await member(env, m.user.id, { m: inside });
    return inside ? graceCancel(env, m.user.id, true) : graceStart(env, m.user.id);
  }
  if (!inside) await graceCancel(env, m.user.id, false);
  // вступил в закрытый канал — сразу проверим, подписан ли он на основной
  const main = inside ? await isMember(env, env.MAIN_CHANNEL, m.user.id) : undefined;
  await member(env, m.user.id, { p: inside, m: main });
  if (inside && !main) await graceStart(env, m.user.id, "notsub"); // попал на полку в обход заявки — 24 часа на подписку
}

/* ---------------- 24 часа на возврат в основной канал ---------------- */

const GRACE_MS = 24 * 3600e3;
function returnKb(d, env) {
  const ch = (d && d.channel) || {};
  const kb = [];
  if (ch.url) kb.push([{ text: "📢 Подписаться на основной канал", url: ch.url }]);
  if (env.PRIVATE_INVITE) kb.push([{ text: "🔒 Заявка на Книжную полку", url: env.PRIVATE_INVITE }]);
  return kb;
}
// reason: "unsub" — только что отписался от основного; "notsub" — на полке, но на основной не подписан
async function graceStart(env, uid, reason = "unsub") {
  if (!(await isMember(env, env.PRIVATE_CHANNEL_ID, uid))) { await member(env, uid, { p: false }); return; }
  const D = await db(env).catch(() => null);
  if (!D) return;
  const until = Date.now() + GRACE_MS;
  const r = await D.prepare("INSERT INTO grace (id, until) VALUES (?1, ?2) ON CONFLICT(id) DO NOTHING").bind(uid, until).run();
  if (r.meta && r.meta.changes === 0) return; // уже предупреждали
  await track(env, "grace", "warn");
  const d = await data(env).catch(() => null);
  const name = (d && d.channel && d.channel.name) || "основной канал";
  await tg(env, "sendMessage", {
    chat_id: uid, parse_mode: "HTML",
    text: `⚠️ ${reason === "unsub" ? `Вы отписались от основного канала «${esc(name)}».` : `Вы на Книжной полке, но не подписаны на основной канал «${esc(name)}».`}\n\nКнижная полка доступна только подписчикам основного канала. <b>Подпишитесь снова в течение 24 часов</b> — и доступ сохранится. Иначе через 24 часа бот уберёт вас с Книжной полки.\n\nВернуться можно будет в любой момент: подписка на основной канал + заявка на Книжную полку, она одобрится автоматически.`,
    reply_markup: { inline_keyboard: returnKb(d, env).slice(0, 1) },
  });
}
async function graceCancel(env, uid, resubscribed) {
  const D = await db(env).catch(() => null);
  if (!D) return;
  const r = await D.prepare("DELETE FROM grace WHERE id = ?1").bind(uid).run();
  if (!resubscribed || !r.meta || !r.meta.changes) return;
  await track(env, "grace", "back");
  await tg(env, "sendMessage", { chat_id: uid, text: "✅ Спасибо, что вернулись! Доступ к Книжной полке сохранён." });
}
// раз в 15 минут: убрать с Книжной полки тех, у кого истекли 24 часа
async function graceSweep(env) {
  const D = await db(env).catch(() => null);
  if (!D) return 0;
  // лимит Cloudflare — 50 запросов к Telegram за запуск: убираем до 6 человек и проверяем до 4 за раз
  const due = (await D.prepare("SELECT id FROM grace WHERE until <= ?1 ORDER BY until LIMIT 6").bind(Date.now()).all()).results || [];
  let d = null, n = 0;
  for (const { id } of due) {
    await D.prepare("DELETE FROM grace WHERE id = ?1").bind(id).run();
    if (await isMember(env, env.MAIN_CHANNEL, id)) continue;          // уже вернулся
    if (!(await isMember(env, env.PRIVATE_CHANNEL_ID, id))) continue; // сам ушёл с полки
    // убрать без вечного бана: бан и сразу разбан — человек сможет вступить снова
    const b = await tg(env, "banChatMember", { chat_id: env.PRIVATE_CHANNEL_ID, user_id: id });
    if (!b.ok) { console.log("ban failed", id, b.description); continue; }
    await tg(env, "unbanChatMember", { chat_id: env.PRIVATE_CHANNEL_ID, user_id: id, only_if_banned: true });
    await member(env, id, { m: false, p: false });
    await track(env, "grace", "removed");
    n++;
    d = d || (await data(env).catch(() => null));
    await tg(env, "sendMessage", {
      chat_id: id, parse_mode: "HTML",
      text: "🔒 Доступ к Книжной полке закрыт: прошло 24 часа, а подписки на основной канал нет.\n\n<b>Вы всегда можете вернуться</b>: подпишитесь на основной канал, затем отправьте заявку на Книжную полку — она одобрится автоматически.",
      reply_markup: { inline_keyboard: returnKb(d, env) },
    });
  }
  await graceAudit(env, D);
  return n;
}
// известные боту люди с Книжной полки без подписки на основной канал (или с неизвестной) — проверить и дать 24 часа
async function graceAudit(env, D) {
  const list = (await D.prepare("SELECT id FROM members WHERE p = 1 AND (m = 0 OR m IS NULL) AND id NOT IN (SELECT id FROM grace) ORDER BY upd LIMIT 4").all()).results || [];
  for (const { id } of list) {
    if (await isMember(env, env.MAIN_CHANNEL, id)) { await member(env, id, { m: true }); continue; }
    await member(env, id, { m: false });
    await graceStart(env, id, "notsub");
    // если graceStart не завёл отсчёт (человека уже нет на полке) — он помечен p = 0 и больше не попадёт в выборку
  }
}

async function onJoinRequest(env, r) {
  if (String(r.chat.id) !== String(env.PRIVATE_CHANNEL_ID)) return;
  const uid = r.from.id;
  const chatForMsg = r.user_chat_id || uid;
  if (await isMember(env, env.MAIN_CHANNEL, uid)) {
    await tg(env, "approveChatJoinRequest", { chat_id: r.chat.id, user_id: uid });
    await track(env, "join", "ok");
    await member(env, uid, { m: true, p: true });
    await tg(env, "sendMessage", {
      chat_id: chatForMsg, parse_mode: "HTML",
      text: `✅ Заявка в «${esc(r.chat.title)}» одобрена.\n\nТеперь вам доступен каталог: нажмите /start.`,
    });
    return;
  }
  await tg(env, "declineChatJoinRequest", { chat_id: r.chat.id, user_id: uid });
  await track(env, "join", "no");
  await member(env, uid, { m: false, p: false });
  const d = await data(env).catch(() => null);
  const ch = (d && d.channel) || {};
  const kb = [];
  if (ch.url) kb.push([{ text: "📢 Подписаться на основной канал", url: ch.url }]);
  if (env.PRIVATE_INVITE) kb.push([{ text: "🔒 Отправить заявку снова", url: env.PRIVATE_INVITE }]);
  await tg(env, "sendMessage", {
    chat_id: chatForMsg, parse_mode: "HTML",
    text: `Чтобы вступить в «${esc(r.chat.title)}», сначала подпишитесь на основной канал${ch.name ? ` «${esc(ch.name)}»` : ""}, а затем отправьте заявку ещё раз — она одобрится автоматически.`,
    reply_markup: { inline_keyboard: kb },
  });
}

/* ---------------- настройка ---------------- */

async function setup(env, origin) {
  const out = [];
  const add = (ok, t) => out.push(`<li>${ok ? "✅" : "❌"} ${esc(t)}</li>`);
  const me = await tg(env, "getMe");
  add(me.ok, me.ok ? `Бот: @${me.result.username}` : `Ключ бота не подходит: ${me.description}`);
  if (!me.ok) return out;
  const wh = await tg(env, "setWebhook", {
    url: `${origin}/tg`,
    secret_token: env.WEBHOOK_SECRET,
    allowed_updates: ["message", "callback_query", "inline_query", "chat_join_request", "chat_member"],
    drop_pending_updates: true,
  });
  add(wh.ok, wh.ok ? "Адрес бота подключён (webhook)" : `Webhook: ${wh.description}`);
  const cmd = await tg(env, "setMyCommands", { commands: COMMANDS.map(([command, description]) => ({ command, description })) });
  add(cmd.ok, "Команды в кнопке «Меню»");
  const mb = await tg(env, "setChatMenuButton", { menu_button: { type: "commands" } });
  add(mb.ok, "Кнопка «Меню» слева внизу");
  for (const [name, chat] of [["основном канале", env.MAIN_CHANNEL], ["закрытом канале", env.PRIVATE_CHANNEL_ID]]) {
    if (!chat) { add(false, `Не задан ${name === "основном канале" ? "MAIN_CHANNEL" : "PRIVATE_CHANNEL_ID"}`); continue; }
    const r = await tg(env, "getChatMember", { chat_id: chat, user_id: me.result.id });
    const isAdm = r.ok && ["administrator", "creator"].includes(r.result.status);
    add(isAdm, isAdm ? `Бот — администратор в ${name}` : `Бот не администратор в ${name} (${r.description || r.result && r.result.status})`);
    if (isAdm && chat === env.PRIVATE_CHANNEL_ID) {
      add(!!r.result.can_invite_users, r.result.can_invite_users ? "Бот может одобрять заявки в закрытый канал" : "Дайте боту право «Пригласительные ссылки» в закрытом канале");
      add(!!r.result.can_restrict_members, r.result.can_restrict_members ? "Бот может убирать с Книжной полки отписавшихся от основного" : "Дайте боту право «Ban users» (Блокировка) в закрытом канале — иначе отписавшиеся от основного останутся на полке");
    }
  }
  add(!!env.PRIVATE_INVITE, env.PRIVATE_INVITE ? "Ссылка-приглашение в закрытый канал задана" : "Не задана PRIVATE_INVITE");
  try { const d = await data(env); add(true, `Каталог загружен: ${books(d.books.length)}`); }
  catch (e) { add(false, `Каталог не загрузился: ${e.message}`); }
  return out;
}

/* ---------------- вход ---------------- */

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(graceSweep(env).catch((e) => console.log("sweep failed", e && e.stack || e)));
  },
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (url.pathname === "/tg" && request.method === "POST") {
      if (request.headers.get("x-telegram-bot-api-secret-token") !== env.WEBHOOK_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const u = await request.json().catch(() => null);
      if (!u) return new Response("ok");
      const job = (async () => {
        try {
          if (u.message) await onMessage(env, u.message);
          else if (u.callback_query) await onCallback(env, u.callback_query);
          else if (u.inline_query) await onInline(env, u.inline_query);
          else if (u.chat_join_request) await onJoinRequest(env, u.chat_join_request);
          else if (u.chat_member) await onChatMember(env, u.chat_member);
        } catch (e) {
          console.log("update failed", e && e.stack || e);
        }
      })();
      ctx.waitUntil(job);
      return new Response("ok");
    }

    // программа сверки присылает id тех, кто на Книжной полке без основного канала.
    // Бот ничего не делает вслепую: в обычной проверке (раз в 15 минут) он сам перепроверит каждого в Telegram
    // и только тогда даст 24 часа.
    if (url.pathname === "/import" && request.method === "POST") {
      if (!env.WEBHOOK_SECRET || request.headers.get("x-booknix-key") !== env.WEBHOOK_SECRET) {
        return Response.json({ ok: false, error: "неверный ключ" }, { status: 403 });
      }
      const body = await request.json().catch(() => null);
      const ids = [...new Set(((body && body.ids) || []).map(Number).filter((x) => Number.isSafeInteger(x) && x > 0))].slice(0, 20000);
      const D = await db(env).catch(() => null);
      if (!D) return Response.json({ ok: false, error: "нет базы статистики" }, { status: 500 });
      const t = day();
      for (let i = 0; i < ids.length; i += 50) {
        await D.batch(ids.slice(i, i + 50).map((id) =>
          D.prepare("INSERT INTO members (id, m, p, upd) VALUES (?1, NULL, 1, '2000-01-01') ON CONFLICT(id) DO UPDATE SET p = 1, upd = '2000-01-01' WHERE id NOT IN (SELECT id FROM grace)").bind(id)));
      }
      const per = 4 * 4 * 24; // проверяет до 4 человек раз в 15 минут
      return Response.json({ ok: true, received: ids.length, hours: Math.ceil(ids.length / per * 24) });
    }

    if (url.pathname === "/setup") {
      if (!env.WEBHOOK_SECRET || url.searchParams.get("key") !== env.WEBHOOK_SECRET) {
        return new Response("Нужен параметр ?key=… (значение WEBHOOK_SECRET)", { status: 403, headers: { "content-type": "text/plain; charset=utf-8" } });
      }
      const items = await setup(env, url.origin);
      return new Response(`<!doctype html><meta charset="utf-8"><title>Booknix bot</title><body style="font:16px system-ui;max-width:640px;margin:40px auto;padding:0 16px"><h1>Booknix — проверка бота</h1><ul style="line-height:1.8">${items.join("")}</ul><p>Если всё ✅ — откройте бота в Telegram и нажмите «Запустить».</p></body>`,
        { headers: { "content-type": "text/html; charset=utf-8" } });
    }

    return new Response("Booknix bot is running", { headers: { "content-type": "text/plain; charset=utf-8" } });
  },
};
