// いつも最新を開く場所(/n/home-…)と、スマホ通知。署名は Python の出力(golden.json の page)で確かめる。
import { beforeEach, describe, expect, it, vi } from "vitest";
import golden from "../golden/golden.json";
import worker from "../src/index";
import { type Env } from "../src/line";
import { type TestDB, makeDB } from "./d1";

const g = golden.page;
const HOME = `/n/home-1-${g.home_sig}`;
const DAY = `/n/20261119-morning-1-${g.sig}`;
const APPLE = "https://web.push.apple.com/abc";
let db: TestDB;
let env: Env;
let jwk: JsonWebKey;
let pub: CryptoKey;
let sent: { url: string; init: RequestInit }[];
let status: (url: string) => number;

const req = (path: string, method = "GET", body?: string, headers: Record<string, string> = {}) =>
  worker.fetch(new Request(`https://w.example${path}`, { method, body, headers }) as any, env);
const add = (endpoint: unknown) => req(`${HOME}/push`, "POST", JSON.stringify({ endpoint }));
const notify = (sig = g.notify_sig, body = g.notify_body, path = DAY) => req(`${path}/notify`, "POST", body, { "X-Signature": sig });
const putPage = (key: string) => db.raw.prepare("INSERT INTO kv (key, value, updated_at) VALUES (?, 'x', '')").run(key);
const pushes = () => db.rows("SELECT value FROM kv WHERE key LIKE 'push:%' ORDER BY value").map((r) => r.value);

beforeEach(async () => {
  const pair = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
  jwk = (await crypto.subtle.exportKey("jwk", pair.privateKey)) as JsonWebKey;
  pub = pair.publicKey;
  db = makeDB();
  env = { DB: db.d1, LINE_CHANNEL_SECRET: g.secret, LINE_CHANNEL_ACCESS_TOKEN: "t", GITHUB_DISPATCH_TOKEN: "g", VAPID_PRIVATE_JWK: JSON.stringify(jwk) };
  sent = [];
  status = () => 201;
  vi.spyOn(console, "warn").mockImplementation(() => {});
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => { sent.push({ url, init }); return new Response(null, { status: status(url) }); });
});

describe("いつも最新を開く場所", () => {
  it("一番新しい回へ移る。同じ日は夜が新しく、他人の回は見ない", async () => {
    putPage("page:20261118:evening:1");
    putPage("page:20261119:morning:1");
    putPage("page:20261120:morning:11");
    const r = await req(HOME);
    expect(r.status).toBe(302);
    expect(r.headers.get("Location")).toBe(`https://w.example${DAY}`);
    expect(r.headers.get("Cache-Control")).toBe("no-store");
    putPage("page:20261119:evening:1");
    expect((await req(HOME)).headers.get("Location")).toContain("/n/20261119-evening-1-");
  });
  it("まだ1回も無い時は待ってもらい、署名違いは開けない", async () => {
    expect((await req(HOME)).status).toBe(503);
    for (const p of ["", "/manifest", "/message", "/push"]) expect((await req(HOME.replace("home-1", "home-2") + p)).status).toBe(404);
  });
  it("ホーム画面のアイコンは最新を開く場所から始まる", async () => {
    const m = (await (await req(`${HOME}/manifest`)).json()) as any;
    expect([m.start_url, m.scope, m.display]).toEqual([HOME, "/n/", "standalone"]);
    const icon = await req(m.icons[0].src);
    expect(icon.headers.get("Content-Type")).toBe("image/png");
    expect([...new Uint8Array(await icon.arrayBuffer()).slice(1, 4)]).toEqual([80, 78, 71]);
    expect((await req("/n/sw.js")).headers.get("Content-Type")).toContain("javascript");
  });
});

describe("端末の登録", () => {
  it("同じ端末は1つだけ・やめられる・10台を超えたら古い順に消える", async () => {
    expect(((await (await req(`${HOME}/push`)).json()) as any).key).toMatch(/^B[\w-]{86}$/);
    await add(APPLE);
    await add(APPLE);
    expect(pushes()).toEqual([APPLE]);
    await req(`${HOME}/push`, "DELETE", JSON.stringify({ endpoint: APPLE }));
    expect(pushes()).toEqual([]);
    for (let i = 0; i < 12; i++) await add(`https://fcm.googleapis.com/${i}`);
    expect(pushes()).toHaveLength(10);
  });
  it("通知サービス以外の送り先は受け付けない", async () => {
    for (const e of ["https://evil.example/x", "http://web.push.apple.com/x", "https://push.apple.com.evil.example/x",
      "https://fcm.googleapis.com:8443/x", "https://a@fcm.googleapis.com/x", "x", null, 1]) expect((await add(e)).status, String(e)).toBe(400);
    expect(pushes()).toEqual([]);
  });
  it("鍵を入れるまでは、登録も送信もできないと答える", async () => {
    delete env.VAPID_PRIVATE_JWK;
    expect(((await (await req(`${HOME}/push`)).json()) as any).key).toBeNull();
    expect((await add(APPLE)).status).toBe(405);
    expect((await notify()).status).toBe(503);
  });
});

describe("通知を送る", () => {
  it("正しい署名付きで全端末へ送り、消えた端末は登録から外す", async () => {
    putPage(g.key);
    await add(APPLE);
    await add("https://fcm.googleapis.com/gone");
    await add("https://fcm.googleapis.com/busy");
    status = (u) => (u.endsWith("gone") ? 410 : u.endsWith("busy") ? 500 : 201);
    expect(await (await notify()).json()).toEqual({ ok: true, sent: 1, failed: 1 });
    expect(pushes()).toEqual(["https://fcm.googleapis.com/busy", APPLE]);
    expect(await (await req(`${HOME}/message`)).json()).toEqual([{ kind: "news", title: "見出し", body: "本文", age: expect.any(Number) }]);
    const auth = (sent.find((s) => s.url === APPLE)!.init.headers as any).Authorization as string;
    const [, h, c, s] = /^vapid t=([\w-]+)\.([\w-]+)\.([\w-]+), k=B/.exec(auth)!;
    expect(JSON.parse(Buffer.from(c, "base64url").toString()).aud).toBe("https://web.push.apple.com");
    expect(await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, pub, Buffer.from(s, "base64url"), Buffer.from(`${h}.${c}`))).toBe(true);
  });
  it("ページの URL を知っているだけ・中身を変えた依頼では送れない", async () => {
    putPage(g.key);
    await add(APPLE);
    for (const r of [await notify(""), await notify(g.sig), await notify(g.notify_sig, g.notify_body.replace("本文", "別")), await req(`${DAY}/notify`)]) {
      expect(r.status).toBe(403);
    }
    expect(sent).toEqual([]);
  });
  it("D1 が読めない時は、少し後に開くよう案内する", async () => {
    env.DB = { prepare: () => { throw new Error("D1_ERROR"); } } as any;
    vi.spyOn(console, "error").mockImplementation(() => {});
    for (const p of [DAY, HOME]) {
      const r = await req(p);
      expect(r.status).toBe(503);
      expect(await r.text()).toContain("もう一度開いてください");
    }
  });
  it("まだ開けないページは知らせない", async () => {
    await add(APPLE);
    expect((await notify()).status).toBe(409);
    expect(sent).toEqual([]);
  });
});
