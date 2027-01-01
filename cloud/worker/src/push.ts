// スマホの通知(Web Push)。文面は kv に置き、端末の Service Worker が取りに来る(payload を送ると端末ごとの暗号化が要るため)。
import type { Env } from "./line";

const MAX_DEVICES = 10;
// 端末が名乗る送り先へ Worker が POST するので、通知サービスの決まったホストだけを受け付ける
const PUSH_HOSTS = [/^fcm\.googleapis\.com$/, /\.push\.apple\.com$/, /^updates\.push\.services\.mozilla\.com$/, /\.notify\.windows\.com$/];

const b64url = (b: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(b))).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
const fromB64url = (s: string) => Uint8Array.from(atob(s.replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0));
const utf8 = (s: string) => new TextEncoder().encode(s);

/** 通知の登録に使う公開鍵(秘密鍵の JWK から作る)。未設定なら null=通知は使えない。 */
export function publicKey(env: Env): string | null {
  if (!env.VAPID_PRIVATE_JWK) return null;
  const { x, y } = JSON.parse(env.VAPID_PRIVATE_JWK) as { x: string; y: string };
  return b64url(new Uint8Array([4, ...fromB64url(x), ...fromB64url(y)]));
}

/** 「この通知は登録元のサーバーが出した」と示す短命の署名(RFC 8292)。 */
async function authorization(env: Env, endpoint: string, origin: string, now: Date): Promise<string> {
  const key = await crypto.subtle.importKey("jwk", JSON.parse(env.VAPID_PRIVATE_JWK!) as JsonWebKey,
    { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const claims = { aud: new URL(endpoint).origin, exp: Math.floor(now.getTime() / 1000) + 12 * 3600, sub: origin };
  const head = `${b64url(utf8(JSON.stringify({ typ: "JWT", alg: "ES256" })))}.${b64url(utf8(JSON.stringify(claims)))}`;
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, utf8(head));
  return `vapid t=${head}.${b64url(sig)}, k=${publicKey(env)}`;
}

const prefix = (subId: number) => `push:${subId}:`;
async function deviceKey(subId: number, endpoint: string): Promise<string> {
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8(endpoint))).slice(0, 12);
  return prefix(subId) + [...h].map((b) => b.toString(16).padStart(2, "0")).join("");
}
async function devices(db: D1Database, subId: number): Promise<{ key: string; value: string }[]> {
  const p = prefix(subId);
  const { results } = await db.prepare("SELECT key, value FROM kv WHERE key >= ? AND key < ? ORDER BY updated_at")
    .bind(p, `push:${subId};`).all<{ key: string; value: string }>(); // ';' は ':' の次の文字
  return results;
}
const put = (db: D1Database, key: string, value: string, now: Date) =>
  db.prepare("INSERT OR REPLACE INTO kv (key, value, updated_at) VALUES (?, ?, ?)")
    .bind(key, value, now.toISOString().slice(0, 19) + "Z").run();
const del = (db: D1Database, key: string) => db.prepare("DELETE FROM kv WHERE key = ?").bind(key).run();

/** 端末の登録。送り先の形がおかしければ false。古い端末から順に落として増え続けないようにする。 */
export async function addDevice(db: D1Database, subId: number, endpoint: unknown, now: Date): Promise<boolean> {
  if (typeof endpoint !== "string" || endpoint.length > 1000) return false;
  let url: URL;
  try { url = new URL(endpoint); } catch { return false; }
  if (url.protocol !== "https:" || url.port || url.username || !PUSH_HOSTS.some((h) => h.test(url.hostname))) return false;
  await put(db, await deviceKey(subId, endpoint), endpoint, now);
  for (const old of (await devices(db, subId)).slice(0, -MAX_DEVICES)) await del(db, old.key);
  return true;
}

export async function removeDevice(db: D1Database, subId: number, endpoint: unknown): Promise<void> {
  if (typeof endpoint === "string") await del(db, await deviceKey(subId, endpoint));
}

export type Kind = "news" | "alert";
// 続けて届いた時に片方の文面が消えないよう、種類ごとに置く
const messageKey = (subId: number, kind: Kind) => `pushmsg:${subId}:${kind}`;

/** 端末が出す文面。新しい順。age は置いてからの秒数。 */
export async function messages(db: D1Database, subId: number, now: Date): Promise<unknown[]> {
  const { results } = await db.prepare("SELECT value, updated_at FROM kv WHERE key IN (?, ?) ORDER BY updated_at DESC")
    .bind(messageKey(subId, "news"), messageKey(subId, "alert")).all<{ value: string; updated_at: string }>();
  return results.map((r) => ({ ...JSON.parse(r.value), age: Math.floor((now.getTime() - Date.parse(r.updated_at)) / 1000) }));
}

/** その人の全端末へ送る。もう受け取れない端末(404/410)は登録を消す。 */
export async function sendAll(
  env: Env, subId: number, kind: Kind, title: string, body: string, origin: string, now: Date,
): Promise<{ sent: number; failed: number }> {
  await put(env.DB, messageKey(subId, kind), JSON.stringify({ kind, title, body }), now);
  let sent = 0;
  let failed = 0;
  for (const d of await devices(env.DB, subId)) {
    try {
      const res = await fetch(d.value, {
        method: "POST",
        headers: { Authorization: await authorization(env, d.value, origin, now), TTL: "43200", Urgency: "high", Topic: kind },
      });
      if (res.ok) sent++;
      else if (res.status === 404 || res.status === 410) await del(env.DB, d.key);
      else { failed++; console.warn(`通知の送信に失敗 status=${res.status}`); }
    } catch (e) {
      failed++;
      console.warn("通知の送信に失敗", e);
    }
  }
  return { sent, failed };
}

/** 端末で動く係。文面を取りに行けない時も、iOS は何か出さないと登録を取り消すので決まった文を出す。 */
export const SERVICE_WORKER = `
var home = new URL(self.location.href).searchParams.get("h") || "";
var HOME = /^\\/n\\/home-\\d+-[0-9a-f]{32}$/.test(home) ? home : null;
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener("push", function (e) {
  e.waitUntil(fetch(HOME + "/message", { cache: "no-store" }).then(function (r) { return r.json(); })
    .catch(function () { return []; }).then(function (list) {
      // 続けて届いた分も落とさない: 一番新しい物と、10分以内に置かれた物を出す(同じ種類は上書き)
      var show = list.filter(function (m, i) { return i === 0 || m.age < 600; });
      if (!show.length) show = [{ kind: "news", title: "ニュースが更新されました", body: "" }];
      return Promise.all(show.map(function (m, i) {
        return self.registration.showNotification(m.title,
          { body: m.body, icon: "/n/icon.png", tag: "xnews-" + m.kind, renotify: i === 0 });
      }));
    }));
});
self.addEventListener("notificationclick", function (e) {
  e.notification.close();
  if (!HOME) return;
  e.waitUntil(self.clients.matchAll({ type: "window" }).then(function (list) {
    return list.length && list[0].navigate ? list[0].focus().then(function (c) { return c.navigate(HOME); })
      .catch(function () { return self.clients.openWindow(HOME); }) : self.clients.openWindow(HOME);
  }));
});
`;
