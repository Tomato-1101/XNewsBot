// ニュースのページ(/n/…)と、そのページの「AI解説」。
// HTML は Python(xnewsbot/page.py)が作って kv に置いた物をそのまま返す。ここでは見た目を組み立てない。
import {
  MAX_RUNNING, MOCK_DATE, NO_PUSH, claimExplain, explainStatus, inQuietHours, localNow, runningCount, staleBefore,
  startExplain, toItem, toSub,
} from "./events";
import { ICON_PNG } from "./icon";
import type { Env } from "./line";
import { SERVICE_WORKER, addDevice, messages, publicKey, removeDevice, sendAll } from "./push";
import { type Item, titleHash } from "./specs";

const PATH = /^\/n\/(\d{4})(\d{2})(\d{2})-(morning|evening)-(\d{1,15})-([0-9a-f]{32})(\/explain|\/notify)?$/;
// いつも最新の回を開く場所。ホーム画面のアイコンと通知はここを開く
const HOME = /^\/n\/home-(\d{1,15})-([0-9a-f]{32})(\/manifest|\/message|\/push)?$/;

// 非公開のジャンルが入る人もいるので、検索に載せない・リンク先にこのページの URL を渡さない。
// キャッシュは本人の端末だけ(no-store にすると、元の記事から戻った時に読んでいた場所が消える)
const HEADERS = {
  "X-Robots-Tag": "noindex, nofollow",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Cache-Control": "private, no-cache",
};
// スクリプトの制限(ハッシュ)は HTML 側の meta にある。両方が効く
const CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; " +
  "img-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

function html(body: string, status = 200): Response {
  return new Response(body, {
    status, headers: { ...HEADERS, "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": CSP },
  });
}

function message(text: string, status: number): Response {
  return html(
    `<!DOCTYPE html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">` +
      `<meta name="color-scheme" content="light dark"><title>XNewsBot</title>` +
      `<body style="margin:0;padding:32px 16px;font:16px/1.75 -apple-system,'Hiragino Sans','Yu Gothic UI',sans-serif">${text}</body></html>`,
    status,
  );
}

const json = (v: unknown, status = 200) =>
  new Response(JSON.stringify(v), { status, headers: { ...HEADERS, "Content-Type": "application/json", "Cache-Control": "no-store" } });

/** xnewsbot/page.py の _mac と同じ計算(32桁の16進)。 */
async function sign(secret: string, msg: string): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(msg))).slice(0, 16);
  return [...mac].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function verify(secret: string, msg: string, hex: string): Promise<boolean> {
  const want = await sign(secret, msg);
  let diff = want.length ^ hex.length;
  for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ hex.charCodeAt(i);
  return diff === 0;
}

/** kv の値(gzip + base64)を HTML に戻す。 */
async function unpack(value: string): Promise<string> {
  const bytes = Uint8Array.from(atob(value), (c) => c.charCodeAt(0));
  return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
}

export async function handlePage(env: Env, request: Request, url: URL, now: Date = new Date()): Promise<Response> {
  try {
    return await route(env, request, url, now);
  } catch (e) {
    // 取り込み中などで D1 が短く読めない時
    console.error("ページの処理に失敗", e);
    return message("いまは開けません。1〜2分たってから、もう一度開いてください。", 503);
  }
}

async function route(env: Env, request: Request, url: URL, now: Date): Promise<Response> {
  if (url.pathname === "/n/icon.png") {
    return new Response(Uint8Array.from(atob(ICON_PNG), (c) => c.charCodeAt(0)),
      { headers: { "Content-Type": "image/png", "Cache-Control": "public, max-age=86400" } });
  }
  if (url.pathname === "/n/sw.js") {
    return new Response(SERVICE_WORKER,
      { headers: { ...HEADERS, "Content-Type": "text/javascript; charset=utf-8", "Cache-Control": "no-cache" } });
  }
  const h = HOME.exec(url.pathname);
  if (h) return handleHome(env, request, url, Number(h[1]), h[2], h[3] ?? "", now);
  const m = PATH.exec(url.pathname);
  if (!m || !env.LINE_CHANNEL_SECRET) return message("ページが見つかりません。", 404);
  const [, y, mo, d, slot, subId, sig, action] = m;
  const ymd = y + mo + d;
  if (!(await verify(env.LINE_CHANNEL_SECRET, `xnewsbot-page:v1:${subId}:${ymd}:${slot}`, sig))) {
    return message("ページが見つかりません。", 404);
  }
  if (action === "/notify") return handleNotify(env, request, url, Number(subId), `page:${ymd}:${slot}:${subId}`, now);
  if (action) {
    if (request.method !== "GET" && request.method !== "POST") return json({ status: "failed" }, 405);
    try {
      return await handleExplain(env, request.method === "POST", `${y}-${mo}-${d}`, slot, Number(subId),
        url.searchParams.get("a") ?? "", now);
    } catch (e) {
      console.error("ページの AI解説に失敗", e);
      return json({ status: "failed", message: "いまはAI解説を使えません。時間をおいてもう一度押してください。" }, 500);
    }
  }
  if (request.method !== "GET" && request.method !== "HEAD") return message("ページが見つかりません。", 404);
  const value = await env.DB.prepare("SELECT value FROM kv WHERE key = ?").bind(`page:${ymd}:${slot}:${subId}`)
    .first<string>("value");
  if (!value) return message("ニュースのページを準備しています。1〜2分たってから、もう一度開いてください。", 503);
  return html(await unpack(value));
}

async function handleHome(
  env: Env, request: Request, url: URL, subId: number, sig: string, action: string, now: Date,
): Promise<Response> {
  const secret = env.LINE_CHANNEL_SECRET;
  if (!secret || !(await verify(secret, `xnewsbot-home:v1:${subId}`, sig))) return message("ページが見つかりません。", 404);
  const home = `/n/home-${subId}-${sig}`;
  const read = request.method === "GET" || request.method === "HEAD";
  if (action === "/push") {
    if (read) return json({ key: publicKey(env) });
    const body = (await request.json().catch(() => null)) as { endpoint?: unknown } | null;
    if (request.method === "DELETE") {
      await removeDevice(env.DB, subId, body?.endpoint);
      return json({ ok: true });
    }
    if (request.method !== "POST" || !publicKey(env)) return json({ ok: false }, 405);
    const ok = await addDevice(env.DB, subId, body?.endpoint, now);
    return json({ ok }, ok ? 200 : 400);
  }
  if (!read) return message("ページが見つかりません。", 404);
  if (action === "/message") {
    return json(await messages(env.DB, subId, now));
  }
  if (action === "/manifest") {
    const body = {
      name: "ニュース", short_name: "ニュース", lang: "ja", id: home, start_url: home, scope: "/n/", display: "standalone",
      background_color: "#f6f6f3", theme_color: "#f6f6f3", icons: [{ src: "/n/icon.png", sizes: "192x192", type: "image/png" }],
    };
    return new Response(JSON.stringify(body), { headers: { ...HEADERS, "Content-Type": "application/manifest+json" } });
  }
  // 朝と夜では夜が新しい。文字の並びでは evening < morning なので、日付を先に・枠を後から見る
  const { results } = await env.DB.prepare("SELECT key FROM kv WHERE key LIKE 'page:%' AND key LIKE ?")
    .bind(`%:${subId}`).all<{ key: string }>();
  const last = results.map((r) => r.key.split(":")).filter((k) => k[3] === String(subId))
    .sort((a, b) => a[1].localeCompare(b[1]) || b[2].localeCompare(a[2])).pop();
  if (!last) return message("ニュースのページを準備しています。朝の更新の後に、もう一度開いてください。", 503);
  const [, ymd, slot] = last;
  const day = await sign(secret, `xnewsbot-page:v1:${subId}:${ymd}:${slot}`);
  return new Response(null, {
    status: 302, headers: { ...HEADERS, "Cache-Control": "no-store", Location: `${url.origin}/n/${ymd}-${slot}-${subId}-${day}` },
  });
}

/** 配信の処理(xnewsbot/phone.py)からの依頼で、その人の端末に知らせる。ページの URL を知っているだけでは送れない。 */
async function handleNotify(env: Env, request: Request, url: URL, subId: number, key: string, now: Date): Promise<Response> {
  const body = await request.text();
  if (request.method !== "POST" || !(await verify(env.LINE_CHANNEL_SECRET, `xnewsbot-notify:v1:${key}:${body}`,
    request.headers.get("X-Signature") ?? ""))) return json({ ok: false }, 403);
  if (!publicKey(env)) return json({ ok: false, error: "VAPID_PRIVATE_JWK が未設定" }, 503);
  const { title, body: text, kind } = JSON.parse(body) as { title: string; body: string; kind: "news" | "alert" };
  // 開けないページを知らせない(D1 への反映が遅れている時)
  if (kind !== "alert" && !(await env.DB.prepare("SELECT 1 AS n FROM kv WHERE key = ?").bind(key).first())) {
    return json({ ok: false, error: "ページがまだ無い" }, 409);
  }
  return json({ ok: true, ...(await sendAll(env, subId, kind === "alert" ? "alert" : "news", title, text, url.origin, now)) });
}

/** その日・スロットの記事のうち、見出しの目印が一致するもの(id や順番は取り込み直しで別の記事を指すので使わない)。 */
async function findItem(db: D1Database, date: string, slot: string, hash: string): Promise<Item | null> {
  const { results } = await db.prepare(
    "SELECT n.* FROM newsitem n JOIN genredigest g ON g.id = n.genre_digest_id WHERE g.digest_date = ? AND g.slot = ?",
  ).bind(date, slot).all<Record<string, unknown>>();
  for (const r of results) if ((await titleHash((r.title as string) ?? "")) === hash) return toItem(r);
  return null;
}

/** GET=いまの状態、POST=無ければ作り始める。できあがりはページに出すだけで、LINE には送らない(通数を使わない)。 */
async function handleExplain(
  env: Env, start: boolean, date: string, slot: string, subId: number, hash: string, now: Date,
): Promise<Response> {
  const no = (text: string) => json({ status: "failed", message: text });
  if (date === MOCK_DATE) return no("これは見本（架空の記事）なので、AI解説は作れません。");
  const item = /^[0-9a-f]{8}$/.test(hash) ? await findItem(env.DB, date, slot, hash) : null;
  if (!item) return no("配信が作り直されたため、この記事のAI解説は作れません。");

  const stale = staleBefore(now);
  const report = async (): Promise<Response | null> => {
    const st = await explainStatus(env.DB, item, stale);
    if (st.status === "done") return json({ status: "done", text: st.text });
    if (st.status !== "running") return null;
    // updated_at は UTC の「YYYY-MM-DD HH:MM:SS.ffffff」
    const since = Date.parse(st.updated_at.slice(0, 19).replace(" ", "T") + "Z");
    return json({ status: "running", elapsed: Math.max(0, Math.floor((now.getTime() - since) / 1000)) });
  };
  const current = await report();
  if (current) return current;
  if (!start) return no("AI解説を作れませんでした。時間をおいてもう一度押してください。");

  // 朝の記事選びと同じ AI の枠を使うので、その日の配信が終わるまでは作らない
  const row = await env.DB.prepare("SELECT * FROM subscriber WHERE id = ?").bind(subId).first<Record<string, unknown>>();
  if (!row) return no("いまはAI解説を使えません。");
  const sub = toSub(row);
  if (inQuietHours(now, sub.tz) && sub.last_morning_on !== localNow(now, sub.tz).date) {
    return no("朝の配信の準備中です。8:30を過ぎてからもう一度押してください。");
  }
  const job = await claimExplain(env.DB, item, now, NO_PUSH);
  if (!job) {
    const other = await report(); // 確認の直後に別の人が先に押した
    if (other) return other;
    const n = await runningCount(env.DB, stale);
    return no(n >= MAX_RUNNING ? "いまほかの記事のAI解説を作っています。少し後にもう一度押してください。" : "いまはAI解説を使えません。");
  }
  if (!(await startExplain(env, job, now))) return no("いまはAI解説を使えません。時間をおいてもう一度押してください。");
  return json({ status: "running", elapsed: 0 });
}
