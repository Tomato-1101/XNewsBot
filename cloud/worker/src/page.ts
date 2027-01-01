// ニュースのページ(/n/…)と、そのページの「AI解説」。
// HTML は Python(xnewsbot/page.py)が作って kv に置いた物をそのまま返す。ここでは見た目を組み立てない。
import {
  MAX_RUNNING, MOCK_DATE, NO_PUSH, claimExplain, explainStatus, inQuietHours, localNow, runningCount, staleBefore,
  startExplain, toItem, toSub,
} from "./events";
import type { Env } from "./line";
import { type Item, titleHash } from "./specs";

const PATH = /^\/n\/(\d{4})(\d{2})(\d{2})-(morning|evening)-(\d{1,15})-([0-9a-f]{32})(\/explain)?$/;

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
  "base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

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

/** URL の署名が正しいか(xnewsbot/page.py の _sig と同じ計算)。 */
async function verify(secret: string, msg: string, hex: string): Promise<boolean> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(msg))).slice(0, 16);
  let diff = 0;
  mac.forEach((b, i) => { diff |= b ^ parseInt(hex.slice(i * 2, i * 2 + 2), 16); });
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
  const m = PATH.exec(url.pathname);
  if (!m || !env.LINE_CHANNEL_SECRET) return message("ページが見つかりません。", 404);
  const [, y, mo, d, slot, subId, sig, explain] = m;
  const ymd = y + mo + d;
  if (!(await verify(env.LINE_CHANNEL_SECRET, `xnewsbot-page:v1:${subId}:${ymd}:${slot}`, sig))) {
    return message("ページが見つかりません。", 404);
  }
  if (explain) {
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
