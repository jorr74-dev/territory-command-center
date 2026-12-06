"""Regression gates for every rep delivery sink, including legacy financial plans."""
import ast
import json
from pathlib import Path

import pandas as pd

from territory_command_center import rep_mode as rm
from test_rep_mode import cfg, make_fetch, TODAY


def test_unknown_financial_columns_and_legacy_why_fail_closed(cfg, tmp_path):
    plan, _ = rm.run_rep_mode(rep_text='alex', area_text='dallas', week_text='2026-11-02',
        out_dir=tmp_path / 'initial', today=TODAY, fetch=make_fetch([]), cfg_path=cfg, use_osrm=False)
    for frame in (plan.route, plan.candidates, plan.skipped):
        frame['revenue_total'] = 87654.32
        frame['raw_financial'] = [{'balance': 98765}] * len(frame)
        frame['why'] = '2026 YTD $87,654; revenue 87654.32'
        frame['scheduled'] = 'Meeting 2026-11-04 10:00'
    plan.notes.append('Revenue total $87,654')
    plan.rep['financial_total'] = 87654.32
    plan.area['revenue'] = 87654.32
    paths = rm.write_outputs(plan, tmp_path / 'out', manager=True)
    for kind in ('md', 'html', 'csv', 'json'):
        text = paths[kind].read_text(encoding='utf-8')
        assert '$' not in text
        assert '87654' not in text and '87,654' not in text
        assert 'revenue_total' not in text and 'raw_financial' not in text
    assert '87654' in paths['json_manager'].read_text(encoding='utf-8')
    safe = json.loads(paths['json'].read_text(encoding='utf-8'))
    assert safe['daily_summary'] == plan.daily_summary
    assert safe['week'] == ['2026-11-02', '2026-11-08']
    assert safe['route'][0]['address'] == plan.route.iloc[0]['address']
    assert safe['route'][0]['leg_miles_est'] == plan.route.iloc[0]['leg_miles_est']


def test_default_does_not_publish_raw_act(cfg, tmp_path):
    rm.run_rep_mode(rep_text='alex', area_text='dallas', week_text='2026-11-02',
        out_dir=tmp_path, today=TODAY, fetch=make_fetch([]), cfg_path=cfg, use_osrm=False)
    assert not list(tmp_path.glob('*act_raw*'))


def test_ui_rejects_legacy_session_results():
    # Trace the actual UI sink without importing the side-effectful whole dashboard.
    source = (rm.ROOT / 'app.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert 'rep_mode_result' not in strings  # old cached manager artifacts must never render
    assert 'rep_mode_safe_result_v2' in strings
    assert 'rep_mode_dl_json' in strings


def test_offline_replay_from_saved_act_raw_makes_no_calls(cfg, tmp_path):
    calls = []
    rm.run_rep_mode(rep_text='alex', area_text='dallas', week_text='2026-11-02', out_dir=tmp_path / 'live',
                    today=TODAY, fetch=make_fetch(calls), cfg_path=cfg, use_osrm=False, manager=True)
    raw = json.loads(next((tmp_path / 'live' / 'manager-only').glob('*_act_raw.json')).read_text(encoding='utf-8'))

    def no_fetch(path):
        raise AssertionError('offline replay must not call ACT')

    _, paths = rm.run_rep_mode(rep_text='alex', area_text='dallas', week_text='2026-11-02', out_dir=tmp_path / 'replay',
                               today=TODAY, fetch=no_fetch, cfg_path=cfg, use_osrm=False, act_override=raw)
    assert set(paths) == {'md', 'html', 'csv', 'json'}
    for kind in ('md', 'html', 'csv', 'json'):
        text = paths[kind].read_text(encoding='utf-8')
        assert '$' not in text
        assert not any(col in text for col in rm.MANAGER_ONLY_COLUMNS)
    assert 'TRINITY OAK CIGARS' in paths['md'].read_text(encoding='utf-8')


def test_cli_manager_flag_writes_separate_manager_files(cfg, tmp_path, monkeypatch, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location('rep_mode_cli', rm.ROOT / 'rep_mode.py')
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    captured = {}
    real = cli.run_rep_mode

    def fake(**kw):
        captured.update(kw)
        return real(**{**kw, 'fetch': make_fetch([]), 'cfg_path': cfg, 'use_osrm': False})

    monkeypatch.setattr(cli, 'run_rep_mode', fake)
    assert cli.main(['--rep', 'alex', '--area', 'dallas', '--week', '2026-11-02', '--today', TODAY.isoformat(),
                     '--out', str(tmp_path / 'safe'), '--no-osrm']) == 0
    out = capsys.readouterr().out
    assert captured['manager'] is False and '$' not in out.split('[saved')[0]
    assert not list((tmp_path / 'safe').glob('*_manager*'))
    assert cli.main(['--rep', 'alex', '--area', 'dallas', '--week', '2026-11-02', '--today', TODAY.isoformat(),
                     '--out', str(tmp_path / 'mgr'), '--no-osrm', '--manager']) == 0
    names = {p.name for p in (tmp_path / 'mgr').glob('*_manager*')}
    assert len(names) == 4 and any(n.endswith('_manager_stops.csv') for n in names)
    assert '$' in next((tmp_path / 'mgr').glob('*_manager.md')).read_text(encoding='utf-8')
