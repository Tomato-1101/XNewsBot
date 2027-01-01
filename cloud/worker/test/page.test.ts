// ニュースのページ(/n/…)と、ページの AI解説。署名と kv の形は Python の出力(golden.json の page)で確かめる。
import { createHmac } from "node:crypto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import golden from "../golden/golden.json";
import worker from "../src/index";
import { type Env } from "../src/line";
import { titleHash } from "../src/specs";
import { type TestDB, makeDB } from "./d1";

const SECRET = golden.page.secret;
const DAY = "2026-11-19";
const NOON = new Date("2026-11-19T03:00:00Z"); // 12:00 JST
let db: TestDB;
let env: Env;
let calls: string[];
let githubStatus: number;

const token = (day = DAY, subId = 1, secret = SECRET) => {
  const ymd = day.replaceAll("-", "");
  const sig = createHmac("sha256", secret).update(`xnewsbot-page:v1:${subId}:${ymd}:morning`).digest("hex").slice(0, 32);
  return `${ymd}-morning-${subId}-${sig}`;
};
const req = (path: string, method = "GET") => worker.fetch(new Request(`https://w.example${path}`, { method }) as any, env);
const explain = async (title: string, method = "POST", day = DAY, subId = 1) =>
  (await req(`/n/${token(day, subId)}/explain?a=${await titleHash(title)}`, method)).json() as Promise<any>;
const jobs = () => db.rows("SELECT * FROM newsexplanation ORDER BY id");

function seedItem(title: string, day = DAY): void {
  db.raw.prepare("INSERT OR IGNORE INTO genredigest (id, digest_date, slot, genre, created_at) VALUES (?, ?, 'morning', 'AI', ?)")
    .run(day === DAY ? 1 : 2, day, "2026-11-19 00:00:00.000000");
  db.raw.prepare(
    `INSERT INTO newsitem (genre_digest_id, genre, importance, rank, title, summary, detail, source_urls, source_tweets,
       top_view_count, genres, score) VALUES (?, 'AI', 'small', 0, ?, '', '', '[]', '[]', 0, '[]', 0)`,
  ).run(day === DAY ? 1 : 2, title);
}

beforeEach(() => {
  db = makeDB();
  env = { DB: db.d1, LINE_CHANNEL_SECRET: SECRET, LINE_CHANNEL_ACCESS_TOKEN: "t", GITHUB_DISPATCH_TOKEN: "g" };
  calls = [];
  githubStatus = 204;
  vi.useFakeTimers({ now: NOON, toFake: ["Date"] });
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    calls.push(`${url.split("/").slice(-2)[0]} ${init.body}`);
    return new Response(null, { status: githubStatus });
  });
  db.raw.prepare(
    `INSERT INTO subscriber (id, line_user_id, enabled_genres, pending_genres, morning_hour, morning_minute, evening_hour,
       evening_minute, morning_enabled, evening_enabled, tz, onboarding_step, is_onboarded, last_morning_on, created_at)
     VALUES (1, 'U1', '["AI"]', '[]', 8, 0, 21, 0, 1, 1, 'Asia/Tokyo', 'done', 1, ?, '2026-11-01 00:00:00.000000')`,
  ).run(DAY);
});

describe("ページを開く", () => {
  beforeEach(() => {
    db.raw.prepare("INSERT INTO kv (key, value, updated_at) VALUES (?, ?, '')").run(golden.page.key, golden.page.value);
  });

  it("Python が作った URL と値で開け、検索にも他所にも漏れないヘッダーが付く", async () => {
    const r = await req(`/n/20261119-morning-1-${golden.page.sig}?a=abcd1234`);
    expect(r.status).toBe(200);
    expect(await r.text()).toBe(golden.page.html);
    expect(r.headers.get("Content-Type")).toBe("text/html; charset=utf-8");
    expect(r.headers.get("X-Robots-Tag")).toBe("noindex, nofollow");
    expect(r.headers.get("Referrer-Policy")).toBe("no-referrer");
    expect(r.headers.get("Cache-Control")).toBe("private, no-cache");
    expect(r.headers.get("Content-Security-Policy")).toContain("default-src 'none'");
  });

  it("署名が違う・ほかの人や日付に付け替えた URL は 404", async () => {
    const sig = golden.page.sig;
    for (const p of [
      `20261119-morning-1-${"0".repeat(32)}`, `20261119-morning-2-${sig}`, `20261118-morning-1-${sig}`,
      `20261119-evening-1-${sig}`, `20261119-morning-1-${sig.slice(0, 31)}`, `20261119-morning-1-${sig}/x`, token(DAY, 1, "other"), "",
    ]) {
      const r = await req(`/n/${p}`);
      expect([p, r.status]).toStrictEqual([p, 404]);
      expect(await r.text()).not.toContain("日本語");
    }
    expect((await req(`/n/${token()}`, "DELETE")).status).toBe(404);
  });

  it("まだ届いていないページは「準備しています」", async () => {
    const r = await req(`/n/${token("2026-11-20")}`);
    expect(r.status).toBe(503);
    env.DB = { prepare: () => { throw new Error("D1_ERROR"); } } as any; // D1 が読めない時も、英語のエラー画面にしない
    const down = await req(`/n/${token()}`);
    expect(down.status).toBe(503);
    expect(await down.text()).toContain("もう一度開いてください");
    expect(await r.text()).toContain("準備しています");
  });
});

describe("ページの AI解説", () => {
  it("宛先なし・0通で確保して起動し、できたら本文を返す。LINE には何も送らない", async () => {
    seedItem("見出しA");
    expect(await explain("見出しA")).toStrictEqual({ status: "running", elapsed: 0 });
    expect(jobs()).toMatchObject([{ status: "running", title: "見出しA", push_to: "", push_cost: 0 }]);
    expect(calls).toStrictEqual([`explain.yml {"ref":"main","inputs":{"explanation_id":"${jobs()[0].id}"}}`]);

    vi.setSystemTime(new Date(NOON.getTime() + 42_000));
    expect(await explain("見出しA", "GET")).toStrictEqual({ status: "running", elapsed: 42 });
    expect(await explain("見出しA")).toStrictEqual({ status: "running", elapsed: 42 }); // 押し直しても作り直さない
    db.raw.exec("UPDATE newsexplanation SET status = 'done', text = '解説の本文'");
    expect(await explain("見出しA")).toStrictEqual({ status: "done", text: "解説の本文" });
    expect(calls).toHaveLength(1);
  });

  it("GET は作り始めない。失敗・失効した分は押すと作り直す", async () => {
    seedItem("見出しA");
    expect((await explain("見出しA", "GET")).status).toBe("failed");
    expect(jobs()).toHaveLength(0);
    await explain("見出しA");
    vi.setSystemTime(new Date(NOON.getTime() + 16 * 60_000));
    expect((await explain("見出しA", "GET")).status).toBe("failed");
    expect(await explain("見出しA")).toStrictEqual({ status: "running", elapsed: 0 });
    expect(jobs()).toHaveLength(1);
  });

  it("同時に作るのは2件まで", async () => {
    for (const t of ["A", "B", "C"]) seedItem(t);
    await Promise.all([explain("A"), explain("B")]);
    expect((await explain("C")).message).toContain("ほかの記事");
    expect(calls).toHaveLength(2);
  });

  it("朝の時間帯は、その日の配信が終わるまで断る", async () => {
    seedItem("A");
    vi.setSystemTime(new Date("2026-11-18T23:05:00Z")); // 8:05 JST
    db.raw.exec("UPDATE subscriber SET last_morning_on = '2026-11-18'");
    expect((await explain("A")).message).toContain("準備中");
    db.raw.exec(`UPDATE subscriber SET last_morning_on = '${DAY}'`);
    expect((await explain("A")).status).toBe("running");
  });

  it("無い記事・別の日の記事・見本・署名違いでは作らない", async () => {
    seedItem("A");
    seedItem("昨日", "2026-11-18");
    for (const [t, day, id] of [["無い", DAY, 1], ["昨日", DAY, 1], ["A", "2000-01-01", 0]] as const) {
      expect((await explain(t, "POST", day, id)).status).toBe("failed");
    }
    expect((await req(`/n/${token(DAY, 1, "other")}/explain?a=${await titleHash("A")}`, "POST")).status).toBe(404);
    expect((await req(`/n/${token()}/explain?a=zzz`, "POST")).status).toBe(200);
    expect([jobs(), calls]).toStrictEqual([[], []]);
  });

  it("起動に失敗したら確保を手放す", async () => {
    seedItem("A");
    githubStatus = 500;
    expect((await explain("A")).status).toBe("failed");
    expect(jobs()).toMatchObject([{ status: "failed" }]);
  });
});
