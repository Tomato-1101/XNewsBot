"""「Claude・ChatGPT 公式」: Anthropic と OpenAI が公式に新しく出した物を、選ばずに全部載せる(genres.toml の official = true のジャンル)。

- なぜ別の欄か: ほかのジャンルは「重要な物だけ」を選ぶので、更新履歴・研究・サイトに増えたページが落ちる
  (2026-12-21〜23 は公式の30件のうち10件しか届いていなかった)。ここでは選ばず、キュレーションにもレビューにも通さない。
- 集め方: 公式の RSS と、サイトの全ページ一覧(sitemap)。一覧は「前に見た URL に無い物」を新着とする。
  見た URL は記録(official_state.json。クラウドでは d1sync が kv と行き来させる)に短いハッシュで残す。
- 新しい物だけ: 初めて読む取得元は、日付が直近 FIRST_DAYS 日の物だけを出し、残りは見た扱いにする。
  2回目からも、公開日が OLD_DAYS 日より前の物(古い記事の引っ越しなど)は出さない。
- 日本語の見出しと説明はヘッドレス Claude が書く。書けなかった物は公式の題のまま載せる(落とさない)。
- 取得元が落ちた日: 記録を進めないので、次に取れた日に出る。どこを確かめられなかったかは欄の最後に1行出す。
- 記録を書くのは取り込みが済んだ時だけ。同じ日の2回目以降(今すぐ配信・復旧)は、その日の記事を使い回す
  (途中で集め直すと、夕方に出た分がグループの朝の配信に載らないまま「見た」扱いになるため)。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import trafilatura

from . import explain, feature_tip, newsfeeds
from .config import get_settings

ROOT = Path(__file__).resolve().parent.parent
PROMPT_PATH = ROOT / "ops" / "official_prompt.md"
MIRROR = "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/"  # 公式ページから作られた RSS の写し

FIRST_DAYS = 3      # 初めて読む取得元で、新着とみなす日数
OLD_DAYS = 14       # 2回目から、これより前の公開日の物は出さない
MAX_ITEMS = 45      # 1日に載せる上限。超えた分は見た扱いにせず翌日に回す(捨てない)
BULK = 12           # サイトに公開日の無いページが1日でこれより多く増えたら、作り替えとみなして1件にまとめる
READ_MAX = 80       # これより多く増えた日は、1ページずつ開かずにまとめる
TEXT_CHARS = 5000   # 説明を書く材料にする本文の長さ
CODE_CHARS = 30000  # Claude Code は1版に150行を超える変更が載る日があるので長く渡す
BATCH = 6           # claude 1回に書かせる件数
BATCH_CHARS = 45000
WORKERS = 3
TIMEOUT = 300       # 秒。claude 1回分
WRITE_LIMIT = 720   # 秒。全件を書き終える上限。超えたら残りは公式の題で載せる(全体の上限は ops/deliver.sh の960秒)
ATTEMPTS = 2


def _key(url: str) -> str:
    """ヘルプの記事は番号が本体で、題を変えると URL の後ろが変わる。改題した古い記事を新着にしないよう番号までで見分ける。"""
    return re.sub(r"(//support\.claude\.com/en/articles/\d+).*", r"\1", url)


@dataclass
class Entry:
    url: str
    title: str = ""
    published: datetime | None = None
    text: str = ""
    media: str = ""
    key: str = ""                                   # 同じ物かを見分ける名前。空なら url
    keys: list[str] = field(default_factory=list)   # 見た扱いにする名前(まとめた分を含む)

    def __post_init__(self):
        self.key = self.key or _key(self.url)


@dataclass
class Source:
    """取得元。fetch は今ある全部を返す(絞るのは collect)。取れない時は空を返すか例外を投げる。"""
    key: str        # 記録の見出し。変えると「初めて読む」扱いに戻る
    media: str      # 出典として出す名前
    fetch: Callable[[], list[Entry]]
    group: str = ""
    pages: bool = False     # サイトの一覧(URL だけ)。題・日付・本文はページを開いて読む
    dated: bool = True      # False=公開日が分からない取得元。初回は新しいページを見分けられないので、全部見た扱いにする
    body: bool = False      # RSS に中身が無い(題だけ・冒頭だけ)ので、本文はページを開いて読む


# ---------------------------------------------------------------- 取得元

def _feed(*urls: str) -> Callable[[], list[Entry]]:
    """RSS。先頭から順に試し、最初に取れた物を使う(後ろは予備の写し)。"""
    def fetch() -> list[Entry]:
        for url in urls:
            items = newsfeeds.fetch_feed(url, "", within_hours=None)
            if items:
                return [Entry(it.url, it.title, it.published, it.summary) for it in items]
        return []
    return fetch


def parse_claude_code(changelog: str, rss: bytes) -> list[Entry]:
    """Claude Code の版。変更点は全部そろっている CHANGELOG.md から読む(公式 RSS は長い版で3分の1ほどに省かれていた)。
    CHANGELOG.md には日付が無いので、公開日は RSS から足す。"""
    dates = {it.title: it.published for it in newsfeeds.parse_feed(rss, "")} if rss else {}
    parts = re.split(r"^## +(\d[\w.-]*)[^\n]*$", changelog, flags=re.M)
    return [Entry("https://code.claude.com/docs/en/changelog#" + ver.replace(".", "-"), f"Claude Code {ver}", dates.get(ver),
                  body.strip()[:CODE_CHARS]) for ver, body in zip(parts[1::2], parts[2::2])]


def _claude_code() -> list[Entry]:
    md = newsfeeds._get("https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md") or b""
    rss = newsfeeds._get("https://code.claude.com/docs/en/changelog/rss.xml") or b""
    return parse_claude_code(md.decode("utf-8", "replace"), rss)


def parse_platform(md: str) -> list[Entry]:
    """Claude API の更新履歴。日付の見出しの下に1行1件で並ぶ。同じ日付に後から足された分を逃さないよう、行ごとに見分ける。"""
    page = "https://platform.claude.com/docs/en/release-notes/overview"
    parts = re.split(r"^### +([A-Z][a-z]+ \d+(?:st|nd|rd|th)?, 20\d\d)[ \t]*$", md, flags=re.M)
    out = []
    for head, body in zip(parts[1::2], parts[2::2]):
        day = datetime.strptime(re.sub(r"(\d)(?:st|nd|rd|th)", r"\1", head), "%B %d, %Y").replace(tzinfo=UTC)
        anchor = re.sub(r"[^a-z0-9]+", "-", head.lower())
        for line in re.findall(r"^[*-] +(.+(?:\n[ \t]+\S.*)*)", body, re.M):
            text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
            out.append(Entry(f"{page}#{anchor}", f"Claude API {day.month}/{day.day}", day, f"- {text}", key=f"{page}#{anchor}:{text[:80]}"))
    return out


def _platform() -> list[Entry]:
    return parse_platform((newsfeeds._get("https://platform.claude.com/docs/en/release-notes/overview.md") or b"").decode("utf-8", "replace"))


def _claude_dev() -> list[Entry]:
    """Claude の開発者ブログ(claude.dev)。公式ブログの RSS には入らないので、両方を合わせた写しから拾う。"""
    return [e for e in _feed(MIRROR + "feed_claude.xml")() if urlsplit(e.url).hostname == "claude.dev"]


def _codex() -> list[Entry]:
    return [Entry(e["url"], e["title"], e["published"], e.get("text", "")) for e in feature_tip._codex_changelog(text_max=8000)]


def _is_dev_blog(e: Entry) -> bool:
    return urlsplit(e.url).hostname == "developers.openai.com"


def _developer_blog() -> list[Entry]:
    """OpenAI の開発者ブログ。公式の RSS には入らないので、両方を合わせた写しから拾う。
    写しの日付は年を間違えている物がある(2025年の記事が2026年になっていた)ので使わない。"""
    return [Entry(e.url, e.title, None, e.text) for e in _feed(MIRROR + "feed_openai_main.xml")() if _is_dev_blog(e)]


def _openai_news() -> list[Entry]:
    return _feed("https://openai.com/news/rss.xml")() or [e for e in _feed(MIRROR + "feed_openai_main.xml")() if not _is_dev_blog(e)]


def parse_sitemap(xml_text: str, keep: Callable[[str], bool]) -> list[Entry]:
    """サイトの全ページ一覧。lastmod は「最後に直した日」で公開日ではないが、初回の絞り込みの目安に使う。"""
    out = []
    for loc, mod in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>\s*(?:<lastmod>([^<]*)</lastmod>)?", xml_text):
        if keep(loc):
            out.append(Entry(loc.rstrip("/"), published=newsfeeds._parse_date_any(mod)))
    return out


def _sitemap(url: str, keep: Callable[[str], bool]) -> Callable[[], list[Entry]]:
    return lambda: parse_sitemap((newsfeeds._get(url) or b"").decode("utf-8", "replace"), keep)


def _anthropic() -> list[Entry]:
    if out := _sitemap("https://www.anthropic.com/sitemap.xml", lambda u: True)():
        return out
    # 一覧が取れない日は、記事と研究だけでも写しから拾う
    return [Entry(e.url.rstrip("/"), e.title, e.published, e.text)
            for name in ("news", "research", "engineering") for e in _feed(f"{MIRROR}feed_anthropic_{name}.xml")()]


# claude.com のうち載せない物: 翻訳、他社の作った拡張の売り場(約2,700件)、問い合わせ・申し込みの画面。
# 更新履歴と記事は RSS で取る(題と日付が確かなため)
_CLAUDE_SKIP = re.compile(r"https://claude\.com/(?:[a-z]{2}(?:-[a-zA-Z]{2,4})?|marketplace|changelog|resources/articles"
                          r"|contact-sales|form|marketplace-contact-sales)(?:/|$)")


def parse_links(page: str, base: str) -> list[Entry]:
    """記事の一覧ページ(RSS も sitemap も無いサイト)から、同じサイトの「/年/名前」の記事を拾う。"""
    out = {}
    for href in re.findall(r'href="([^"#]+)', page):
        url = urljoin(base, href)
        if urlsplit(url).hostname == urlsplit(base).hostname and re.match(r"/20\d\d/[^/]+", urlsplit(url).path):
            url = re.sub(r"(?:/index\.html|/)$", "", url)
            out.setdefault(url, Entry(url))
    return list(out.values())


def _links(url: str) -> Callable[[], list[Entry]]:
    return lambda: parse_links((newsfeeds._get(url) or b"").decode("utf-8", "replace"), url)


SOURCES = [
    Source("claude-changelog", "Claude 更新履歴", _feed(*feature_tip.CHANGELOG_FEEDS), body=True),
    Source("claude-code", "Claude Code 更新履歴", _claude_code, group="Claude Code"),
    Source("claude-api", "Claude API 更新履歴", _platform, group="Claude API"),
    Source("anthropic", "Anthropic 公式", _anthropic, pages=True),
    Source("claude-articles", "Claude 公式ブログ",
           _feed("https://claude.com/resources/articles/rss.xml", MIRROR + "feed_claude.xml"), body=True),
    Source("claude-dev", "Claude 開発者ブログ", _claude_dev, body=True),
    Source("alignment", "Anthropic 安全性研究", _links("https://alignment.anthropic.com/"), pages=True, dated=False),
    Source("circuits", "Anthropic 仕組みの研究", _links("https://transformer-circuits.pub/"), pages=True, dated=False),
    Source("claude-site", "Claude 公式サイト",
           _sitemap("https://claude.com/sitemap.xml", lambda u: not _CLAUDE_SKIP.match(u)), pages=True, dated=False),
    Source("claude-help", "Claude ヘルプ",
           _sitemap("https://support.claude.com/sitemap.xml", lambda u: "/en/articles/" in u), pages=True, dated=False),
    Source("claude-docs", "Claude Code 説明書",
           _sitemap("https://code.claude.com/docs/sitemap.xml", lambda u: "/docs/en/" in u), pages=True, dated=False),
    Source("openai-release", "ChatGPT 更新履歴", _feed("https://openai.com/products/release-notes/rss.xml")),
    Source("codex", "Codex 更新履歴", _codex, group="Codex CLI"),
    Source("openai-news", "OpenAI 公式", _openai_news, body=True),
    Source("openai-dev", "OpenAI 開発者ブログ", _developer_blog, dated=False, body=True),
]


# ---------------------------------------------------------------- 記録

def state_path() -> Path:
    return Path(get_settings().db_path).resolve().parent / "official_state.json"


def load_state() -> dict:
    """{"date": 最後に載せた日, "items": その日の記事, "known": {取得元: [Entry.key のハッシュ]}}。無い・壊れている時は空。"""
    try:
        s = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    s = s if isinstance(s, dict) else {}
    return {"date": s.get("date") or "", "items": list(s.get("items") or []), "known": dict(s.get("known") or {})}


def save_state(out: dict, day: date) -> None:
    """取り込んだ分を見た扱いにする。同じ日に使い回した時は known が空なので何も変わらない。"""
    s = load_state()
    for key, hashes in out.get("known", {}).items():
        s["known"][key] = list(dict.fromkeys(s["known"].get(key, []) + hashes))
    s.update(date=day.isoformat(), items=out["items"])
    state_path().write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def _h(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:10]


# ---------------------------------------------------------------- 新着の絞り込み

_PAGE_DATE = re.compile(r'(?:datePublished|publishedOn|article:published_time)[^0-9]{1,20}(20\d\d-\d\d-\d\d[0-9T:.Z+-]*)')


def read_page(e: Entry, src: Source) -> None:
    """ページを開いて本文を埋める。サイトの一覧から来た物は題と公開日も読む。開けなくても、新着なので落とさない。"""
    page = (newsfeeds._get(e.url) or b"").decode("utf-8", "replace")
    if src.pages and (page or not e.title):     # e.title がある=写しの RSS から来た物で、題と日付は確か
        t = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
        name = re.split(r" \\ | \| | - Claude Code Docs", newsfeeds.strip_html(t.group(1)))[0].strip() if t else ""
        e.title = name or e.title or urlsplit(e.url).path.rsplit("/", 1)[-1].replace("-", " ")
        # 一覧の日付は「直した日」なので使わない。違う日付がいくつもあるのは記事を並べたページで、そのページの公開日ではない
        days = {d[:10]: d for d in _PAGE_DATE.findall(page)}
        e.published = newsfeeds._parse_date_any(next(iter(days.values()))) if len(days) == 1 else None
    try:
        text = (trafilatura.extract(page) or "")[:TEXT_CHARS] if page else ""
    except Exception:  # 読めない作りのページ。分かっている分だけで載せる
        text = ""
    e.text = max(e.text, text, key=len)


def _merge(group: str, entries: list[Entry]) -> Entry:
    """同じ道具の版を新しい順に1件へまとめる。"""
    entries = sorted(entries, key=lambda e: e.published or datetime.min.replace(tzinfo=UTC), reverse=True)
    if len(entries) == 1:
        return entries[0]
    texts: dict[str, list[str]] = {}    # 版 → 変更点。Claude API は同じ日の変更が1件ずつ来る
    for e in entries:
        texts.setdefault(e.title, []).append(e.text)
    names = [t.removeprefix(group).strip() for t in texts]
    more = f"（ほか{len(names) - 1}回分: {'、'.join(names[1:])}）" if len(names) > 1 else ""
    return Entry(entries[0].url, f"{group} {names[0]}{more}", entries[0].published,
                 "\n\n".join("\n".join([f"# {t}", *xs]) for t, xs in texts.items())[:CODE_CHARS], entries[0].media,
                 keys=[k for e in entries for k in e.keys])


def fresh(src: Source, entries: list[Entry], known: dict[str, list[str]], now: datetime) -> tuple[list[Entry], list[str]]:
    """(新着, 見た扱いにするハッシュ)。新着の分のハッシュは含めない(載せると決めた時に足す)。"""
    first = src.key not in known
    seen = {h for hs in known.values() for h in hs}     # 予備の写しに切り替わった日も、別の取得元で見た物を出さない
    limit = now - timedelta(days=FIRST_DAYS if first else OLD_DAYS)
    unseen = [e for e in list({e.key: e for e in reversed(entries)}.values())[::-1] if _h(e.key) not in seen]
    if first and not src.dated:
        return [], [_h(e.key) for e in unseen]

    def is_old(e: Entry) -> bool:
        return e.published < limit if e.published else first

    # サイトの一覧の日付は「最後に直した日」。公開日はそれより前なので、ここで古い物は本当に古い
    new = [e for e in unseen if not is_old(e)]
    if (src.pages or src.body) and len(new) <= READ_MAX:
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda e: read_page(e, src), new))
        new = [e for e in new if not is_old(e)]
    undated = [e for e in new if src.pages and (not e.title or not e.published)]
    if len(undated) > BULK:
        new = [e for e in new if e not in undated] + [
            Entry(undated[0].url, f"{src.media}に新しいページが{len(undated)}件", None,
                  "\n".join(f"{e.title} {e.url}".strip() for e in undated)[:TEXT_CHARS], keys=[e.key for e in undated])]
    for e in new:
        e.media, e.keys = src.media, e.keys or [e.key]
    if src.group:   # その道具の版だけをまとめる(アプリの更新やお知らせは1件ずつ)
        versions = [e for e in new if e.title.startswith(src.group)]
        new = [e for e in new if e not in versions] + ([_merge(src.group, versions)] if versions else [])
    new.sort(key=lambda e: e.published or now, reverse=True)
    taken = {k for e in new for k in e.keys}
    return new, [_h(e.key) for e in unseen if e.key not in taken]


def collect(known: dict[str, list[str]], now: datetime) -> tuple[list[Entry], dict[str, list[str]], list[str]]:
    """(新着, 見た扱いにする {取得元: ハッシュ}, 取れなかった取得元の名前)。1つ落ちてもほかは続ける。"""
    def one(src: Source):
        try:
            entries = src.fetch()
        except Exception as e:  # 形の崩れ・受信の途中切れ
            print(f"  公式: {src.media} を読めず ({e!r})", file=sys.stderr)
            entries = []
        if not entries:     # どの取得元も過去の分が必ず載っているので、0件は「新着なし」ではなく失敗
            return None
        return fresh(src, entries, known, now)

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(one, SOURCES))
    out: list[Entry] = []
    marks: dict[str, list[str]] = {}
    failed = []
    taken: set[str] = set()
    for src, res in zip(SOURCES, results):
        if res is None:
            failed.append(src.media)
            continue
        new, old = res
        marks[src.key] = old
        for e in new:
            if e.key not in taken and len(out) >= MAX_ITEMS:
                continue    # 見た扱いにしない(翌日に出る)
            marks[src.key] += [_h(k) for k in e.keys]
            if e.key not in taken:
                taken.add(e.key)
                out.append(e)
        print(f"  公式: {src.media} 新着{len(new)}", file=sys.stderr)
    if failed:
        print(f"  公式: 取れなかった取得元 {'、'.join(failed)}", file=sys.stderr)
    return out, marks, failed


# ---------------------------------------------------------------- 日本語の見出しと説明

def build_prompt(batch: list[tuple[int, Entry]]) -> str:
    data = [{"id": i, "source": e.media, "title": e.title, "url": e.url,
             "published": e.published.date().isoformat() if e.published else "", "text": e.text} for i, e in batch]
    return PROMPT_PATH.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, ensure_ascii=False, indent=1))


def parse(text: str, ids: set[int]) -> dict[int, dict]:
    """claude の出力のうち、形の正しい物だけを返す(1件の崩れで残りを捨てない)。"""
    d = json.loads(text[text.index("{"):text.rindex("}") + 1], strict=False)
    out = {}
    for it in d.get("items") or []:
        if not isinstance(it, dict) or it.get("id") not in ids:
            continue
        title, summary, detail = (feature_tip._clean(it.get(k)) for k in ("title", "summary", "detail"))
        if title and summary and detail and re.search(r"[ぁ-んァ-ヶ一-龠]", title):
            out[it["id"]] = {"title": title, "summary": summary, "detail": detail, "big": it.get("big") is True}
    return out


def _batches(entries: list[Entry], ids: list[int]) -> list[list[tuple[int, Entry]]]:
    out: list[list[tuple[int, Entry]]] = []
    size = 0
    for i in ids:
        n = len(entries[i].text)
        if not out or len(out[-1]) >= BATCH or size + n > BATCH_CHARS:
            out.append([])
            size = 0
        out[-1].append((i, entries[i]))
        size += n
    return out


def write(entries: list[Entry], run=explain.run_claude) -> dict[int, dict]:
    """entries の番号 → 日本語の記事。書けなかった番号は入らない(呼び出し側が公式の題で載せる)。"""
    done: dict[int, dict] = {}
    until = time.monotonic() + WRITE_LIMIT

    def one(batch):
        left = int(until - time.monotonic())
        if left < 30:
            return {}
        try:
            return parse(run(build_prompt(batch), timeout=min(TIMEOUT, left)), {i for i, _ in batch})
        except Exception as e:  # 時間切れ・上限・書式の崩れ。残りの組は続ける
            print(f"  公式: 説明を作れず {[i for i, _ in batch]} ({e})", file=sys.stderr)
            return {}

    for _ in range(ATTEMPTS):
        rest = [i for i in range(len(entries)) if i not in done]
        if not rest:
            break
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for got in pool.map(one, _batches(entries, rest)):
                done.update(got)
    return done


def generate(day: date, run=explain.run_claude, now: datetime | None = None) -> dict:
    """今日の欄。{"items": [...], "known": 見た扱いにする分}。取り込み済みの日はその記事を返す。"""
    st = load_state()
    if st["date"] == day.isoformat():
        return {"items": st["items"], "known": {}}
    entries, marks, failed = collect(st["known"], now or datetime.now(UTC))
    written = write(entries, run)
    items = []
    for i, e in enumerate(entries):
        w = written.get(i) or {"title": e.title, "summary": "日本語の説明を作れなかったため、公式の題のまま載せています。",
                               "detail": "日本語の説明を作れなかったため、公式の題のまま載せています。中身は下の公式ページにあります。",
                               "big": False}
        items.append({**w, "url": e.url, "media": e.media, "published": e.published.isoformat() if e.published else ""})
    if failed:
        items.append(_notice(f"今日確かめられなかった公式ページ: {'、'.join(failed)}", "新しい物があれば、次に取れた日に載せます。"))
    return {"items": items, "known": marks}


# ---------------------------------------------------------------- 取り込み用の形

def _notice(title: str, text: str) -> dict:
    return {"title": title, "summary": text, "detail": text, "big": False, "url": "", "media": "", "published": ""}


# 集める処理ごと落ちた日に載せる1件
FAILED = {"items": [_notice("今日は公式ページを確かめられませんでした", "新しい物があれば、次に取れた日に載せます。")]}


def as_curated(out: dict, genre: str) -> tuple[list[dict], list[dict]]:
    """(curated の配列, 出典の配列)。取り込みは重要→通常の中を score の高い順に並べるので、今の並びを score にする。"""
    items, sources = [], []
    for n, it in enumerate(out["items"]):
        idxs = []
        if it["url"]:
            idxs = [len(sources)]
            sources.append({"source": "news", "text": it["title"], "url": it["url"], "media": it["media"], "createdAt": it["published"]})
        items.append({"title": it["title"], "summary": it["summary"], "detail": it["detail"],
                      "importance": "big" if it["big"] else "small", "score": max(100 - n, 0), "genres": [genre], "source_idxs": idxs})
    return items, sources
