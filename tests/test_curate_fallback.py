"""切替と壊れた出力の拒否を、実LLM・LINEなしで検証する。"""
import copy
import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location('curate_fallback', Path(__file__).parents[1] / 'scripts/curate_fallback.py')
cf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cf)


@pytest.fixture
def raw():
    return {'genres': {'AI': [
        {'text': '新しい日本語AIモデルを公開', 'summary': '原文の概要です。', 'source': 'news', 'url': 'https://example.com/a'},
        {'text': '新しい日本語AIモデルを公開', 'source': 'news', 'url': 'https://example.com/b'},
        {'text': '個人のAIへの感想', 'url': 'https://example.com/c'},
        {'text': 'English title', 'source': 'news', 'url': 'https://example.com/d'},
    ], 'ロボティクス': []}}


def test_original_preserves_source_and_omits_duplicates_x_and_english(raw):
    result = cf.original_news(raw)
    assert len(result['genres']['AI']) == 1
    item = result['genres']['AI'][0]
    assert item['title'] == raw['genres']['AI'][0]['text']
    assert item['summary'] == '原文の概要です。'
    assert item['source_idxs'] == [0]
    assert result['genres']['ロボティクス'] == []


def test_valid_claude_never_calls_codex(raw, monkeypatch, tmp_path):
    result = cf.original_news(raw)
    output = tmp_path / 'curated.json'
    output.write_text(json.dumps(result))
    monkeypatch.setattr(cf, 'codex_curate', lambda r: pytest.fail('Codex must not run'))
    assert cf.recover(raw, output, tmp_path / 'reason')[1] == 'claude'


def test_claude_failure_uses_codex(raw, monkeypatch, tmp_path):
    result = cf.original_news(raw)
    monkeypatch.setattr(cf, 'codex_curate', lambda r: result)
    output = tmp_path / 'curated.json'
    output.write_text('stale')
    reason = tmp_path / 'reason'
    assert cf.recover(raw, output, reason, True, 'Claude週間上限') == (result, 'codex')
    assert 'Claude週間上限' in reason.read_text()


def test_both_llms_fail_uses_original(raw, monkeypatch, tmp_path):
    def fail(r):
        raise RuntimeError('Codex limit')
    monkeypatch.setattr(cf, 'codex_curate', fail)
    reason = tmp_path / 'reason'
    result, route = cf.recover(raw, tmp_path / 'missing', reason)
    assert route == 'original'
    assert len(result['genres']['AI']) == 1
    assert 'Codex失敗' in reason.read_text()


@pytest.mark.parametrize('mutation', ['missing', 'idx', 'boolidx', 'score', 'empty', 'big'])
def test_rejects_invalid_outputs(raw, mutation):
    result = cf.original_news(raw)
    item = result['genres']['AI'][0]
    if mutation == 'missing': result['genres'] = {'ロボティクス': [copy.deepcopy(item)]}
    elif mutation == 'idx': item['source_idxs'] = [999]
    elif mutation == 'boolidx': item['source_idxs'] = [True]
    elif mutation == 'score': item['score'] = '30'
    elif mutation == 'empty': result['genres']['AI'] = []
    elif mutation == 'big':
        item['importance'] = 'big'
        result['genres']['AI'] = [copy.deepcopy(item) for _ in range(4)]
    with pytest.raises(ValueError): cf.validate(raw, result)


def test_missing_genre_without_candidates_is_filled(raw, monkeypatch, tmp_path):
    # 分割実行では候補0件のジャンルがどの組にも入らず、merge 結果から欠ける
    result = cf.original_news(raw)
    del result['genres']['ロボティクス']
    output = tmp_path / 'curated.json'
    output.write_text(json.dumps(result))
    monkeypatch.setattr(cf, 'codex_curate', lambda r: pytest.fail('Codex must not run'))
    curated, route = cf.recover(raw, output, tmp_path / 'reason')
    assert route == 'claude'
    assert curated['genres']['ロボティクス'] == []
    assert not (tmp_path / 'reason').exists()


def test_switch_reason_is_logged(raw, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cf, 'codex_curate', lambda r: cf.original_news(r))
    cf.recover(raw, tmp_path / 'missing', tmp_path / 'reason')
    assert '切替理由: Claudeの出力検証失敗' in capsys.readouterr().out

def test_all_empty_original_fails(raw):
    raw['genres']['AI'] = []
    with pytest.raises(ValueError, match='全ジャンル空'):
        cf.original_news(raw)


def test_codex_invocation_is_isolated_and_validated(raw, monkeypatch):
    monkeypatch.setattr(cf.shutil, 'which', lambda name: '/usr/local/bin/codex')
    def run(command, **kwargs):
        assert command[:2] == ['/usr/local/bin/codex', 'exec']
        assert '--ignore-user-config' in command and '--ignore-rules' in command
        assert command[command.index('--sandbox') + 1] == 'read-only'
        assert 'shell_tool' in command and 'apps' in command and 'multi_agent' in command
        assert command[-1] == '-'
        assert '新しい日本語AIモデルを公開' in kwargs['input']
        Path(command[command.index('-o') + 1]).write_text(json.dumps(cf.original_news(raw)))
        return type('Result', (), {'returncode': 0})()
    monkeypatch.setattr(cf.subprocess, 'run', run)
    assert cf.codex_curate(raw) == cf.original_news(raw)


def test_original_deduplicates_urls_across_genres(raw):
    raw['genres']['ロボティクス'] = [dict(raw['genres']['AI'][0], text='同じURLの別見出し')]
    assert cf.original_news(raw)['genres']['ロボティクス'] == []


def test_original_ingest_does_not_advance_watch_state(raw, monkeypatch, tmp_path, session):
    import contextlib
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location('pipeline_fallback_test', Path(__file__).parents[1] / 'scripts/pipeline.py')
    pl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pl)
    state = tmp_path / 'watch_state.json'
    before = '{"date":"2026-10-20","last_until":"2026-10-20T22:15:00Z"}'
    state.write_text(before)
    monkeypatch.setattr(pl.watch, 'state_path', lambda: str(state))
    raw.update(date='2026-10-22', slot='morning', watch={'since': '2026-10-20T22:15:00Z', 'until': '2026-10-21T22:15:00Z'})
    raw['genres']['監視アカウント'] = [{'text': 'An important release', 'url': 'https://x.com/test/status/1'}]
    curated = cf.original_news(raw)
    assert curated['curation_route'] == 'original'
    assert curated['genres']['監視アカウント'] == []
    raw_path, cur_path = tmp_path / 'raw.json', tmp_path / 'cur.json'
    raw_path.write_text(json.dumps(raw))
    cur_path.write_text(json.dumps(curated))
    @contextlib.contextmanager
    def fake_session():
        yield session
    monkeypatch.setattr(pl, 'get_settings', lambda: SimpleNamespace())
    monkeypatch.setattr(pl, 'init_db', lambda: None)
    monkeypatch.setattr(pl, 'get_session', fake_session)
    pl.cmd_ingest(SimpleNamespace(raw=str(raw_path), curated=str(cur_path), date=None, slot=None))
    assert state.read_text() == before


def test_weekly_recap_item_may_have_no_sources(raw):
    """週のまとめ(raw の recaps があるジャンル)は配信履歴から作るので source_idxs が空でも通す。"""
    raw['genres']['競合'] = [{'text': '競合の新しい動き', 'source': 'news', 'url': 'https://example.com/r'}]
    result = cf.original_news(raw)
    recap = dict(copy.deepcopy(result['genres']['競合'][0]), title='今週の競合まとめ', source_idxs=[])
    result['genres']['競合'].append(recap)
    with pytest.raises(ValueError, match='根拠が空'): cf.validate(raw, result)
    raw['recaps'] = {'競合': []}
    cf.validate(raw, result)


def test_meme_item_needs_source_even_on_recap_day(raw):
    """ミームは月曜(recaps のキーあり)でも、根拠の無い記事を通さない。"""
    raw['genres']['ミーム'] = [{'text': 'ミームA', 'source': 'news', 'url': 'https://example.com/m'}]
    raw['recaps'] = {'ミーム': []}
    result = cf.original_news(raw)
    item = dict(title='今週のミームまとめ', summary='', detail='', importance='small', score=40, genres=['ミーム'], source_idxs=[0])
    result['genres']['ミーム'] = [item]
    cf.validate(raw, result)
    item['source_idxs'] = []
    with pytest.raises(ValueError, match='根拠が空'): cf.validate(raw, result)


def test_original_news_leaves_out_memes_and_caps_healthcare(raw):
    """選定が全滅した日の原文配信: ミームの調査結果は出さず、ヘルスケアは目安の件数で止める。"""
    for g in ('ミーム', '健康'):
        raw['genres'][g] = [{'text': f'{g}の話題{i}', 'source': 'news', 'url': f'https://example.com/{g}/{i}'} for i in range(12)]
    got = cf.original_news(raw)['genres']
    assert got['ミーム'] == [] and len(got['健康']) == 4


def test_original_news_leaves_out_security_in_tech(raw):
    """原文配信では重大かどうかを選べないので、テック・ロボの漏えい・攻撃の記事は出さない。ほかの記事は残す。"""
    titles = ['市の職員が1人分の個人情報を漏えい', '病院にランサムウェア攻撃', '小規模サービスでフィッシング被害が発生', 'メール誤送信で顧客の個人情報が外部に',
              '人型ロボットを工場に導入', '半導体の新工場が稼働']
    raw['genres']['テクノロジー'] = [{'text': t, 'source': 'news', 'url': f'https://example.com/t/{i}'} for i, t in enumerate(titles)]
    raw['genres']['テクノロジー'] += [
        {'text': '市、個人情報入りUSBメモリーを紛失', 'source': 'news', 'url': 'https://example.com/t/a', 'security': True},
        {'text': '通販サイトがおわび', 'summary': '不正アクセスを受けた', 'source': 'news', 'url': 'https://example.com/t/b'}]
    raw['genres'] = {'健康': [{'text': '市、個人情報入り USBメモリーを紛失', 'source': 'news', 'url': 'https://example.com/h/1'},
                             {'text': '別の見出し', 'source': 'news', 'url': 'https://example.com/t/a'},
                             {'text': '新薬を承認', 'source': 'news', 'url': 'https://example.com/h/2'}], **raw['genres']}
    got = cf.original_news(raw)['genres']
    assert [i['title'] for i in got['テクノロジー']] == titles[4:]
    assert [i['title'] for i in got['健康']] == ['新薬を承認']    # 同じ記事が別のジャンルにあっても出さない
