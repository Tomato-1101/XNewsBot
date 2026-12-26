"""配信前の Codex レビューの適用・安全装置を、偽の codex（XNEWS_REVIEW_CMD）だけで検証する。実 Codex・LINE は呼ばない。"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / 'scripts/review_digest.py'
SPEC = importlib.util.spec_from_file_location('review_digest', SCRIPT)
rd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rd)

# 偽の codex: 受け取った引数と標準入力を記録し、FAKE_ANSWER のファイル内容を -o の先へ書く。
# FAKE_RC があればその終了コードで落ち、FAKE_SLEEP があれば眠る。
FAKE = r'''
import json, os, sys, time
args = sys.argv[1:]
Path = __import__("pathlib").Path
log = Path(os.environ["FAKE_LOG"])
log.write_text(json.dumps({"args": args, "stdin": sys.stdin.read()}, ensure_ascii=False))
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
if os.environ.get("FAKE_RC"):
    sys.exit(int(os.environ["FAKE_RC"]))
out = args[args.index("-o") + 1]
Path(out).write_text(Path(os.environ["FAKE_ANSWER"]).read_text())
'''


def item(title, imp='small', score=50, genres=None, idxs=(0,), detail=''):
    return {'title': title, 'summary': f'{title}の要約。', 'detail': detail if imp == 'big' else '',
            'importance': imp, 'score': score, 'genres': genres, 'source_idxs': list(idxs)}


@pytest.fixture
def raw():
    cand = [{'text': f'候補{i}', 'source': 'news', 'url': f'https://example.com/{i}'} for i in range(5)]
    return {'date': '2026-10-29', 'slot': 'morning',
            'genres': {'AI': list(cand), 'テクノロジー': list(cand), 'ロボティクス': list(cand)},
            'recent_titles': {'AI': ['昨日の見出し']},
            'preferences': {'good': [{'genre': 'AI', 'title': '好きな記事'}], 'bad': []}}


@pytest.fixture
def curated():
    return {'curation_route': 'claude', 'genres': {
        'AI': [item('OpenAIが資金調達', 'big', 90, ['AI'], detail='詳細。'),
               item('AIの小ネタ', 'small', 40, ['AI'], (1,)),
               item('AIの続報', 'small', 45, ['AI'], (2,))],
        'テクノロジー': [item('OpenAI資金調達の別記事', 'small', 60, ['テクノロジー']),
                    item('新型スマホ発表', 'small', 55, ['テクノロジー'], (1,))],
        'ロボティクス': [item('大きな話題', 'small', 70, ['ロボティクス'])],
    }}


def run_cli(tmp_path, raw, curated, answer=None, args=(), **env_extra):
    raw_p, cur_p, rep_p = tmp_path / 'raw.json', tmp_path / 'cur.json', tmp_path / 'rep' / 'r.json'
    raw_p.write_text(json.dumps(raw, ensure_ascii=False))
    cur_p.write_text(json.dumps(curated, ensure_ascii=False))
    fake = tmp_path / 'fake_codex.py'
    fake.write_text(FAKE)
    ans = tmp_path / 'answer.txt'
    ans.write_text(answer if isinstance(answer, str) else json.dumps(answer or {'drop': [], 'merge': []},
                                                                    ensure_ascii=False))
    env = {'PATH': '/usr/bin:/bin', 'XNEWS_REVIEW_CMD': f'{sys.executable} {fake}',
           'FAKE_LOG': str(tmp_path / 'fake.log'), 'FAKE_ANSWER': str(ans), **env_extra}
    run = subprocess.run([sys.executable, str(SCRIPT), '--raw', str(raw_p), '--curated', str(cur_p),
                          '--report', str(rep_p), *args], env=env, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return (run.stdout.strip(), json.loads(cur_p.read_text()), json.loads(rep_p.read_text()),
            tmp_path / 'fake.log')


def titles(cur, g):
    return [it['title'] for it in cur['genres'][g]]


def test_drop_and_cross_genre_merge(tmp_path, raw, curated):
    answer = {'drop': [{'id': 'AI/1', 'reason': '中身が無い'}],
              'merge': [{'into': 'AI/0', 'from': ['テクノロジー/0', 'AI/2'], 'summary': '統合後の要約。',
                         'detail': '統合後の詳細。解説: 用語。'}]}
    line, cur, rep, log = run_cli(tmp_path, raw, curated, answer)
    assert line == 'Codex レビュー: 6→3件（除外1・統合2）'
    assert titles(cur, 'AI') == ['OpenAIが資金調達']
    assert titles(cur, 'テクノロジー') == ['新型スマホ発表']
    parent = cur['genres']['AI'][0]
    assert parent['genres'] == ['AI', 'テクノロジー']
    assert parent['summary'] == '統合後の要約。' and parent['detail'] == '統合後の詳細。解説: 用語。'
    # 同じジャンル内の統合だけ根拠を引き継ぐ（別ジャンルの番号は持ち込まない）
    assert parent['source_idxs'] == [0, 2]
    assert cur['curation_route'] == 'claude'
    assert rep['status'] == 'applied' and rep['before'] == 6 and rep['after'] == 3
    assert rep['dropped'] == [{'genre': 'AI', 'title': 'AIの小ネタ', 'reason': '中身が無い'}]
    assert rep['merged'][0]['into'] == {'genre': 'AI', 'title': 'OpenAIが資金調達'}
    # 呼び出しの作法と、Codex へ渡す入力
    called = json.loads(log.read_text())
    args = called['args']
    for flag in ('-m', 'gpt-6.1-sol', '-s', 'read-only', '--skip-git-repo-check', '--output-schema', '-o'):
        assert flag in args
    assert args[-1] == '-'
    assert '"id": "テクノロジー/0"' in called['stdin'] and '昨日の見出し' in called['stdin']
    assert '好きな記事' in called['stdin'] and '## ジャンルの範囲' in called['stdin']


def test_invalid_ops_are_ignored_individually(tmp_path, raw, curated):
    answer = {'drop': [{'id': 'AI/99', 'reason': 'x'}, {'id': '無いジャンル/0', 'reason': 'x'},
                       {'id': 'ロボティクス/0', 'reason': '重複して出る'}, {'id': 'テクノロジー/1', 'reason': '有効'}],
              'merge': [{'into': 'AI/0', 'from': ['AI/0'], 'summary': '', 'detail': ''},
                        {'into': 'ロボティクス/0', 'from': ['AI/2'], 'summary': '', 'detail': ''},
                        {'into': 'AI/1', 'from': [], 'summary': '', 'detail': ''}]}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert line.startswith('Codex レビュー: 6→5件（除外1・統合0）')
    assert titles(cur, 'テクノロジー') == ['OpenAI資金調達の別記事']
    assert titles(cur, 'ロボティクス') == ['大きな話題']
    assert len(titles(cur, 'AI')) == 3
    reasons = [i['reason'] for i in rep['ignored']]
    assert reasons.count('存在しない id') == 2
    assert sum('複数の操作' in r for r in reasons) == 3   # into=from と ロボティクス/0 の drop・merge
    assert 'from が空' in reasons


def test_reject_over_60_percent(tmp_path, raw, curated):
    answer = {'drop': [{'id': i, 'reason': 'x'} for i in ('AI/1', 'AI/2', 'テクノロジー/0', 'テクノロジー/1')],
              'merge': []}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert line.startswith('Codex レビュー失敗のため未レビューで配信')
    assert cur == curated
    assert rep['status'] == 'rejected'


def test_codex_failure_keeps_curated(tmp_path, raw, curated):
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, FAKE_RC='3')
    assert line == 'Codex レビュー失敗のため未レビューで配信: Codex CLI終了コード3'
    assert cur == curated and rep['status'] == 'failed'


def test_broken_json_keeps_curated(tmp_path, raw, curated):
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, '了解しました。JSONは出せません')
    assert line.startswith('Codex レビュー失敗のため未レビューで配信')
    assert cur == curated


def test_json_wrapped_in_text_is_extracted(tmp_path, raw, curated):
    text = '結果です\n```json\n{"drop":[{"id":"AI/1","reason":"x"}],"merge":[]}\n```'
    line, cur, _, _ = run_cli(tmp_path, raw, curated, text)
    assert line == 'Codex レビュー: 6→5件（除外1・統合0）'


def test_missing_codex_command_keeps_curated(tmp_path, raw, curated):
    line, cur, _, _ = run_cli(tmp_path, raw, curated, XNEWS_REVIEW_CMD='/nonexistent/codex')
    assert line.startswith('Codex レビュー失敗のため未レビューで配信')
    assert cur == curated


def test_timeout_keeps_curated(tmp_path, raw, curated, monkeypatch):
    fake = tmp_path / 'fake_codex.py'
    fake.write_text(FAKE)
    monkeypatch.setenv('XNEWS_REVIEW_CMD', f'{sys.executable} {fake}')
    monkeypatch.setenv('FAKE_LOG', str(tmp_path / 'fake.log'))
    monkeypatch.setenv('FAKE_SLEEP', '5')
    monkeypatch.setenv('FAKE_ANSWER', str(tmp_path / 'none.txt'))
    result, rep, line = rd.review(raw, curated, timeout=1)
    assert result is None and rep['status'] == 'failed' and 'Codex が1秒で終わらずタイムアウト' in line


def test_cli_timeout_argument(tmp_path, raw, curated):
    """定刻配信では deliver.sh が --timeout で定刻までの残りを渡す。"""
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, args=('--timeout', '1'), FAKE_SLEEP='5')
    assert 'Codex が1秒で終わらずタイムアウト' in line
    assert cur == curated and rep['status'] == 'failed'


def test_big_limit_and_order(raw, curated):
    curated['genres']['AI'] = [item(f'big{i}', 'big', s, ['AI'], detail='詳細。')
                               for i, s in enumerate((80, 95, 60, 70))] + [item('small高', 'small', 99, ['AI'])]
    result, _, _ = rd.apply(curated, [], [], [])
    ai = result['genres']['AI']
    assert [it['title'] for it in ai] == ['big1', 'big0', 'big3', 'small高', 'big2']
    assert [it['importance'] for it in ai] == ['big', 'big', 'big', 'small', 'small']
    assert ai[-1]['detail'] == ''


@pytest.mark.parametrize('summary, detail, reason', [
    ('あ' * 101, '', 'small の要約が100字超'),
    ('統合後の要約。', '小さい記事の詳細', 'small に detail を書いた（詳細は big だけ）'),
])
def test_merge_failing_rules_is_ignored_whole(tmp_path, raw, curated, summary, detail, reason):
    """統合後の要約・詳細が決まりに合わない merge は丸ごと無視し、両方の記事を残す
    (from だけ消して、吸収した記事の事実が親に入らないまま落ちるのを防ぐ)。"""
    answer = {'drop': [], 'merge': [{'into': 'テクノロジー/0', 'from': ['AI/2'], 'summary': summary,
                                     'detail': detail}]}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert line.startswith('Codex レビュー: 6→6件（除外0・統合0）')
    parent = cur['genres']['テクノロジー'][0]
    assert parent['summary'] == 'OpenAI資金調達の別記事の要約。' and parent['detail'] == ''
    assert parent['genres'] == ['テクノロジー']
    assert 'AIの続報' in titles(cur, 'AI')
    assert [(i['op'], i['reason']) for i in rep['ignored']] == [('merge', reason)]


def test_big_drop_is_rejected_but_big_merge_is_allowed(tmp_path, raw, curated):
    """big のただの除外は機械的に拒否して ignored に理由を残す。big を他の記事へ統合するのは認める。"""
    answer = {'drop': [{'id': 'AI/0', 'reason': '重複'}], 'merge': []}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert sorted(titles(cur, 'AI')) == sorted(titles(curated, 'AI'))  # 並びは score 順に整えられる
    assert rep['ignored'] == [{'op': 'drop', 'detail': {'id': 'AI/0', 'reason': '重複'},
                               'reason': 'big の記事は除外しない（重複なら統合する）'}]

    curated['genres']['テクノロジー'][0] = item('別のbig', 'big', 80, ['テクノロジー'], detail='詳細。')
    answer = {'drop': [], 'merge': [{'into': 'テクノロジー/0', 'from': ['AI/0'], 'summary': '統合後の要約。',
                                     'detail': ''}]}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert line == 'Codex レビュー: 6→5件（除外0・統合1）'
    assert 'OpenAIが資金調達' not in titles(cur, 'AI') and rep['ignored'] == []
    assert cur['genres']['テクノロジー'][0]['genres'] == ['テクノロジー', 'AI']


def test_big_detail_is_passed_in_full(tmp_path, raw, curated):
    """統合後の detail を書けるよう、big の詳細は途中で切らず全文を Codex に渡す。"""
    long_detail = '詳細の書き出し。' + 'い' * 600 + '詳細の最後の一文。'
    curated['genres']['AI'][0]['detail'] = long_detail
    _, _, _, log = run_cli(tmp_path, raw, curated)
    stdin = json.loads(log.read_text())['stdin']
    assert json.dumps(long_detail, ensure_ascii=False) in stdin
    assert 'detail_head' not in stdin


def test_review_emptied_genres_are_recorded(tmp_path, raw, curated):
    """レビューでジャンルが空になったら review_emptied に残す(ingest が前の回の記事を空で置き換えるため)。"""
    answer = {'drop': [{'id': 'ロボティクス/0', 'reason': '範囲外'}], 'merge': []}
    line, cur, _, _ = run_cli(tmp_path, raw, curated, answer)
    assert line == 'Codex レビュー: 6→5件（除外1・統合0）'
    assert cur['genres']['ロボティクス'] == [] and cur['review_emptied'] == ['ロボティクス']
    _, cur, _, _ = run_cli(tmp_path, raw, curated, {'drop': [{'id': 'AI/1', 'reason': 'x'}], 'merge': []})
    assert 'review_emptied' not in cur


def test_big_merge_into_small_is_ignored(tmp_path, raw, curated):
    """big を small の親へ統合する merge は無視する(big の詳細と枠が消えるため)。big 同士は認める。"""
    answer = {'drop': [], 'merge': [{'into': 'テクノロジー/0', 'from': ['AI/0'], 'summary': '', 'detail': ''}]}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert 'OpenAIが資金調達' in titles(cur, 'AI')
    assert [i['reason'] for i in rep['ignored']] == ['big を small へ統合しない（into も big にする）']

    curated['genres']['テクノロジー'][0] = item('別のbig', 'big', 80, ['テクノロジー'], detail='詳細。')
    answer = {'drop': [], 'merge': [{'into': 'テクノロジー/0', 'from': ['AI/0'], 'summary': '', 'detail': ''}]}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert 'OpenAIが資金調達' not in titles(cur, 'AI') and rep['ignored'] == []


def test_private_items_are_never_dropped_or_merged(curated):
    """private のジャンル(競合)は本人向けなので drop も merge も機械的に拒否する(競合→AI・AI→競合・競合どうし)。"""
    curated['genres']['競合'] = [item('競合A', 'small', 52, ['競合']), item('競合B', 'small', 50, ['競合'], (1,))]
    for answer, reason in [
            ({'drop': [{'id': '競合/1', 'reason': '範囲外'}], 'merge': []}, '非公開ジャンルの記事は除外しない'),
            ({'drop': [], 'merge': [{'into': 'AI/1', 'from': ['競合/0'], 'summary': '', 'detail': ''}]},
             '非公開ジャンルの記事は統合しない'),
            ({'drop': [], 'merge': [{'into': '競合/0', 'from': ['AI/1'], 'summary': '', 'detail': ''}]},
             '非公開ジャンルの記事は統合しない'),
            ({'drop': [], 'merge': [{'into': '競合/0', 'from': ['競合/1'], 'summary': '', 'detail': ''}]},
             '非公開ジャンルの記事は統合しない')]:
        drops, merges, ignored = rd.plan(curated, answer)
        assert drops == [] and merges == [] and [i['reason'] for i in ignored] == [reason]
    # 非公開ジャンル以外の merge は今までどおり通る
    drops, merges, ignored = rd.plan(curated, {'drop': [], 'merge': [
        {'into': 'テクノロジー/0', 'from': ['AI/1'], 'summary': '', 'detail': ''}]})
    assert len(merges) == 1 and ignored == []


def test_small_private_detail_survives_review(tmp_path, raw, curated):
    """small の非公開ジャンルの記事の detail は適用後も消えない(review が small の detail を消す経路が無い)。"""
    raw['genres']['競合'] = raw['genres']['AI']
    paper = item('競合A', 'small', 52, ['競合'])
    paper['detail'] = '競合の動きの解説。解説: 用語の説明。'
    curated['genres']['競合'] = [paper]
    answer = {'drop': [{'id': 'AI/1', 'reason': '不要'}], 'merge': []}
    line, cur, rep, _ = run_cli(tmp_path, raw, curated, answer)
    assert line.startswith('Codex レビュー: 7→6件')
    assert cur['genres']['競合'][0]['detail'] == '競合の動きの解説。解説: 用語の説明。'


# ---------------------------------------------------------------- XNEWS_REVIEWER=claude(GitHub Actions)

# 偽の claude: 引数と標準入力を記録し、FAKE_ANSWER の中身を標準出力へ返す(-o は無い)。
FAKE_CLAUDE = r'''
import json, os, sys, time
Path = __import__("pathlib").Path
Path(os.environ["FAKE_LOG"]).write_text(json.dumps({"args": sys.argv[1:], "stdin": sys.stdin.read()}, ensure_ascii=False))
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
if os.environ.get("FAKE_RC"):
    sys.exit(int(os.environ["FAKE_RC"]))
sys.stdout.write(Path(os.environ["FAKE_ANSWER"]).read_text())
'''


def run_cli_claude(tmp_path, raw, curated, answer=None, args=(), **env_extra):
    raw_p, cur_p, rep_p = tmp_path / 'raw.json', tmp_path / 'cur.json', tmp_path / 'rep' / 'r.json'
    raw_p.write_text(json.dumps(raw, ensure_ascii=False))
    cur_p.write_text(json.dumps(curated, ensure_ascii=False))
    fake = tmp_path / 'fake_claude.py'
    fake.write_text(FAKE_CLAUDE)
    ans = tmp_path / 'answer.txt'
    ans.write_text(answer if isinstance(answer, str) else json.dumps(answer or {'drop': [], 'merge': []},
                                                                    ensure_ascii=False))
    env = {'PATH': '/usr/bin:/bin', 'XNEWS_REVIEWER': 'claude', 'XNEWS_REVIEW_CMD': f'{sys.executable} {fake}',
           'FAKE_LOG': str(tmp_path / 'fake.log'), 'FAKE_ANSWER': str(ans), **env_extra}
    run = subprocess.run([sys.executable, str(SCRIPT), '--raw', str(raw_p), '--curated', str(cur_p),
                          '--report', str(rep_p), *args], env=env, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return (run.stdout.strip(), json.loads(cur_p.read_text()), json.loads(rep_p.read_text()),
            tmp_path / 'fake.log')


def test_reviewer_defaults_to_codex(monkeypatch):
    monkeypatch.delenv('XNEWS_REVIEWER', raising=False)
    assert rd.reviewer() == 'codex'
    monkeypatch.setenv('XNEWS_REVIEWER', 'Claude')
    assert rd.reviewer() == 'claude'
    monkeypatch.setenv('XNEWS_REVIEWER', 'gemini')   # 知らない値は既定(codex)
    assert rd.reviewer() == 'codex'


def test_claude_argv_is_opus_without_tools():
    argv = rd.claude_argv(['/bin/claude'])
    assert argv[:4] == ['/bin/claude', '--model', 'opus', '-p']
    assert argv[argv.index('--tools') + 1] == ''            # ツールは1つも与えない
    assert argv[argv.index('--permission-mode') + 1] == 'dontAsk'
    assert argv[argv.index('--setting-sources') + 1] == ''
    for flag in ('--strict-mcp-config', '--no-session-persistence', '--safe-mode'):
        assert flag in argv
    assert not any('Bash' in a or 'Read' in a or 'Web' in a for a in argv)


def test_claude_reviewer_applies_same_answer(tmp_path, raw, curated):
    answer = {'drop': [{'id': 'AI/1', 'reason': 'x'}], 'merge': []}
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    codex_line, codex_cur, _, _ = run_cli(tmp_path / 'a', raw, curated, answer)
    line, cur, rep, log = run_cli_claude(tmp_path / 'b', raw, curated, answer)
    assert line == codex_line.replace('Codex', 'Claude') == 'Claude レビュー: 6→5件（除外1・統合0）'
    assert cur == codex_cur                                  # 同じ回答なら同じ適用結果
    rec = json.loads(log.read_text())
    assert rec['args'] == rd.claude_argv([])                 # プロンプトは引数に載せない
    assert '# 入力 JSON' in rec['stdin'] and '選定基準' in rec['stdin']   # 同じプロンプトを標準入力で渡す


def test_claude_reviewer_extracts_json_from_text(tmp_path, raw, curated):
    text = '結果です\n```json\n{"drop":[{"id":"AI/1","reason":"x"}],"merge":[]}\n```'
    line, _, _, _ = run_cli_claude(tmp_path, raw, curated, text)
    assert line == 'Claude レビュー: 6→5件（除外1・統合0）'


@pytest.mark.parametrize('env_extra', [{'FAKE_RC': '3'}, {'XNEWS_REVIEW_CMD': '/nonexistent/claude'}])
def test_claude_reviewer_failure_keeps_curated(tmp_path, raw, curated, env_extra):
    line, cur, rep, _ = run_cli_claude(tmp_path, raw, curated, **env_extra)
    assert line.startswith('Claude レビュー失敗のため未レビューで配信')
    assert cur == curated and rep['status'] == 'failed'


def test_claude_reviewer_timeout_keeps_curated(tmp_path, raw, curated):
    line, cur, rep, _ = run_cli_claude(tmp_path, raw, curated, args=('--timeout', '1'), FAKE_SLEEP='5')
    assert 'Claude が1秒で終わらずタイムアウト' in line
    assert cur == curated and rep['status'] == 'failed'


def test_claude_reviewer_missing_cli(monkeypatch):
    monkeypatch.delenv('XNEWS_REVIEW_CMD', raising=False)
    monkeypatch.delenv('XNEWS_CLAUDE_BIN', raising=False)
    monkeypatch.setattr(rd.shutil, 'which', lambda name: None)
    with pytest.raises(RuntimeError, match='Claude CLIが見つからない'):
        rd.run_claude('p', 1)


def test_build_input_includes_public_counts_only_for_three_pillars(raw, curated):
    """レビュー入力 JSON の public_counts は公開3本柱(株・AI・テクノロジー)だけを合計する。"""
    curated['genres']['株'] = [item('日経平均上昇', 'small', 60, ['株'])]
    curated['genres']['ビジネス'] = [item('ビジネス記事', 'small', 50, ['ビジネス'])]
    curated['genres']['競合'] = [item('競合A', 'small', 50, ['競合']), item('競合B', 'small', 50, ['競合'])]
    curated['genres']['監視アカウント'] = [item('監視投稿', 'small', 50, ['監視アカウント'])]
    inp = rd.build_input(raw, curated)
    assert inp['public_counts'] == {
        'total': 6,
        'by_genre': {'AI': 3, 'テクノロジー': 2, '株': 1},
    }
    for non_pillar in ('ロボティクス', 'ビジネス', '競合', '監視アカウント'):
        assert non_pillar not in inp['public_counts']['by_genre']


def test_cli_logs_dropped_and_merged_titles_to_stderr_without_body(tmp_path, raw, curated):
    """外した記事・まとめた記事の見出しと理由を配信ログ(stderr)に出し、要約や詳細の本文は出さない。"""
    curated['genres']['AI'][0]['detail'] = '秘密の詳細本文XYZ'
    curated['genres']['AI'][1]['summary'] = '秘密の要約本文ABC'
    answer = {
        'drop': [{'id': 'AI/1', 'reason': '運用者向け脆弱性'}],
        'merge': [{'into': 'AI/0', 'from': ['テクノロジー/0'], 'summary': '統合後の新要約DEF',
                   'detail': '統合後の新詳細GHI'}],
    }
    raw_p, cur_p, rep_p = tmp_path / 'raw.json', tmp_path / 'cur.json', tmp_path / 'rep' / 'r.json'
    raw_p.write_text(json.dumps(raw, ensure_ascii=False))
    cur_p.write_text(json.dumps(curated, ensure_ascii=False))
    fake = tmp_path / 'fake_codex.py'
    fake.write_text(FAKE)
    ans = tmp_path / 'answer.txt'
    ans.write_text(json.dumps(answer, ensure_ascii=False))
    env = {'PATH': '/usr/bin:/bin', 'XNEWS_REVIEW_CMD': f'{sys.executable} {fake}',
           'FAKE_LOG': str(tmp_path / 'fake.log'), 'FAKE_ANSWER': str(ans)}
    run = subprocess.run([sys.executable, str(SCRIPT), '--raw', str(raw_p), '--curated', str(cur_p),
                          '--report', str(rep_p)], env=env, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0
    assert run.stdout.strip() == 'Codex レビュー: 6→4件（除外1・統合1）'
    assert 'レビュー除外 [AI]: AIの小ネタ（理由: 運用者向け脆弱性）' in run.stderr
    assert 'レビュー統合 [AI]: OpenAIが資金調達 ← [テクノロジー] OpenAI資金調達の別記事' in run.stderr
    for secret in ('秘密の詳細本文XYZ', '秘密の要約本文ABC', '統合後の新要約DEF', '統合後の新詳細GHI'):
        assert secret not in run.stderr and secret not in run.stdout


def test_format_detail_lines_truncates_long_reason_to_80_chars():
    """除外理由ログの reason は80字で切る。"""
    long_reason = 'あ' * 120
    lines = rd.format_detail_lines({
        'dropped': [{'genre': 'AI', 'title': '見出し', 'reason': f'  {long_reason}\n改行あり  '}],
        'merged': [],
    })
    assert lines == [f'  レビュー除外 [AI]: 見出し（理由: {"あ" * 80}）']


def test_build_input_tells_meme_recap_day(raw, curated):
    """月曜(recaps にミームのキーがある日。中身が空でも)だけ true。"""
    assert rd.build_input(raw, curated)['meme_recap_day'] is False
    assert rd.build_input({**raw, 'recaps': {'競合': []}}, curated)['meme_recap_day'] is False
    assert rd.build_input({**raw, 'recaps': {'ミーム': []}}, curated)['meme_recap_day'] is True


def test_build_input_passes_meme_since(raw, curated):
    """平日に「前から続いているミーム」を外せるよう、調査が書いた時期をレビューに渡す。"""
    raw = {**raw, 'genres': {**raw['genres'], 'ミーム': [{'text': 'A', 'trend': {'since': '2026年10月から'}}, {'text': 'B'}]}}
    item = dict(title='A', summary='', detail='', importance='small', score=40, genres=['ミーム'])
    curated = {**curated, 'genres': {**curated['genres'], 'ミーム': [{**item, 'source_idxs': [0]}, {**item, 'source_idxs': [1]}]}}
    rows = [r for r in rd.build_input(raw, curated)['items'] if r['id'].startswith('ミーム/')]
    assert rd.build_input({**raw, 'date': '2026-12-26'}, curated)['date'] == '2026-12-26'
    assert rows[0]['meme_since'] == '2026年10月から' and 'meme_since' not in rows[1]
