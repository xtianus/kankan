from datetime import datetime, timedelta, timezone

import pytest

from kankan import boardconfig, boardsettings, doctor, settings_setup
from kankan.config import atomic_write_json
from tests.helpers import add_questions_seed


def role_cards(read):
    """The setting cards of a ``kankan`` list read, without the ``Instructions`` and ``Alerts`` cards."""
    return [card for card in read.cards if card.name not in ('Instructions', 'Alerts')]

def test_build_and_resume_settings_by_name(kproject, fake_trello):
    adapters = boardsettings.adapters_for(kproject.paths)
    reports = []
    settings_setup.ensure(kproject, adapters, say=reports.append)
    cfg = kproject.reload_config()
    assert cfg.settings_list and cfg.settings_list not in cfg.workflow_lists()
    assert fake_trello.state['lists'][cfg.settings_list]['name'] == 'kk: kankan'
    read = kproject.trello.settings_cards(cfg.settings_list)
    assert [card.name for card in role_cards(read)] == ['Implementation Agents', 'Review Agents']
    assert [card.name for card in read.cards][:2] == ['Alerts', 'Instructions']  # alerts F§30.2
    for card in role_cards(read):
        assert card.desc
        assert [c.name for c in card.checklists] == ['claude', 'codex']
        assert all(len([i for i in c.items if i.state == 'complete']) == 1 for c in card.checklists)
    assert 'sonnet/high' in ' '.join(reports)
    settings_setup.ensure(kproject, adapters, say=reports.append)
    assert len(kproject.trello.settings_cards(cfg.settings_list).cards) == 4
    kproject.trello.archive_list(cfg.settings_list)
    settings_setup.ensure(kproject, adapters, say=reports.append)
    assert kproject.trello.settings_cards(cfg.settings_list).list_available
    assert not __import__('kankan.boardconfig', fromlist=['load']).load(kproject.paths).construction


def test_settings_create_retry_does_not_adopt_an_assigned_list(kproject, fake_trello, virtual_time):

    fake_trello.state['lists'][kproject.cfg.backlog]['name'] = 'kk: kankan'
    fake_trello.inject('POST', '^/1/lists$', '503')
    settings_setup.ensure(kproject, boardsettings.adapters_for(kproject.paths), say=lambda text: None)
    cfg = kproject.reload_config()
    assert cfg.settings_list != cfg.backlog
    assert fake_trello.state['lists'][cfg.settings_list]['name'] == 'kk: kankan'


def test_interrupted_items_resume_selected_seed(kproject, monkeypatch):
    adapters = boardsettings.adapters_for(kproject.paths)
    original = kproject.trello.create_check_item
    calls = [0]
    def interrupt(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 3:
            raise RuntimeError('interrupted process')
        return original(*args, **kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(kproject.trello, 'create_check_item', interrupt)
        with pytest.raises(RuntimeError):
            settings_setup.ensure(kproject, adapters, say=lambda text: None)
    settings_setup.ensure(kproject, adapters, say=lambda text: None)
    impl = next(c for c in kproject.trello.settings_cards(kproject.reload_config().settings_list).cards if c.name == 'Implementation Agents')
    selected = [i.name for c in impl.checklists if c.name == 'claude' for i in c.items if i.state == 'complete']
    assert selected == ['sonnet · high']


def test_two_processes_build_one_set_of_cards(kproject):
    import subprocess
    import sys
    script = "from kankan.project import Project; from kankan import settings_setup,boardsettings; import sys; p=Project.open(sys.argv[1]); settings_setup.ensure(p,boardsettings.adapters_for(p.paths),say=lambda text:None)"
    children = [subprocess.Popen([sys.executable, '-c', script, str(kproject.paths.repo)], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    for child in children:
        stdout, stderr = child.communicate(timeout=25)
        assert child.returncode == 0, stderr.decode()
    read = kproject.trello.settings_cards(kproject.reload_config().settings_list)
    assert sorted(c.name for c in read.cards) == ['Alerts', 'Implementation Agents', 'Instructions', 'Review Agents']
    assert all([c.name for c in card.checklists] == ['claude', 'codex'] for card in role_cards(read))


def test_description_setting_has_value_and_help_comment(kproject, monkeypatch):
    monkeypatch.setattr(boardconfig, 'schema', lambda adapters, roles: {'mode': boardconfig.SettingSpec('description', help='allowed safe/fast', default='safe', allowed=['safe', 'fast'])})
    settings_setup.ensure(kproject, boardsettings.adapters_for(kproject.paths), say=lambda text: None)
    read = kproject.trello.settings_cards(kproject.reload_config().settings_list)
    cards = role_cards(read)
    assert len(cards) == 1 and cards[0].desc == 'safe'
    assert not cards[0].checklists
    comments = kproject.trello.comments(cards[0].id)
    assert len(comments) == 1 and comments[0].text.endswith('`kankan:help`')


def test_questions_card_exists_only_with_a_qa_seat(kproject, fake_trello):
    from kankan import seats
    adapters = boardsettings.adapters_for(kproject.paths)
    settings_setup.ensure(kproject, adapters, say=lambda text: None)
    cfg = kproject.reload_config()
    assert [c.name for c in role_cards(kproject.trello.settings_cards(cfg.settings_list))] == ['Implementation Agents', 'Review Agents']
    seats.ensure_created(kproject, 'claude-qa', 'claude')
    add_questions_seed()
    adapters = boardsettings.adapters_for(kproject.paths)
    reports = []
    settings_setup.ensure(kproject, adapters, say=reports.append)
    cards = {c.name: c for c in kproject.trello.settings_cards(cfg.settings_list).cards}
    assert sorted(cards) == ['Alerts', 'Implementation Agents', 'Instructions', 'Q&A Agents', 'Review Agents']
    assert [c.name for c in cards['Q&A Agents'].checklists] == ['claude', 'codex']
    assert all(len([i for i in c.items if i.state == 'complete']) == 1 for c in cards['Q&A Agents'].checklists)
    assert any('Q&A Agents' in report for report in reports)


SEED = 'gpt-6.1-sol · high'
WITHDRAWN = 'retired · medium'
LISTED = 'other · low'


def _settle(fake, card_id):
    fake.state['cards'][card_id]['dateLastActivity'] = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()


def _codex_checklist(project):
    card = next(card for card in project.trello.settings_cards(project.cfg.settings_list).cards
                if card.name == 'Implementation Agents')
    return next(checklist for checklist in card.checklists if checklist.name == 'codex')


def _ticks(project):
    return [item.name for item in _codex_checklist(project).items if item.state == 'complete']


def _models(project, *, include_withdrawn):
    models = {'gpt-6.1-sol': {'efforts': ['high']}, 'other': {'efforts': ['low']}}
    if include_withdrawn:
        models['retired'] = {'efforts': ['medium']}
    atomic_write_json(project.paths.kankan_dir / 'agents.json', {'codex': {'models': models}}, sort_keys=False)


def _observe(project):
    adapters = boardsettings.adapters_for(project.paths)
    boardsettings.apply_read(project, project.trello.settings_cards(project.cfg.settings_list), adapters)


@pytest.fixture
def retick_board(kproject, fake_trello):
    _models(kproject, include_withdrawn=True)
    settings_setup.ensure(kproject, boardsettings.adapters_for(kproject.paths), say=lambda text: None)
    card_id = _codex_checklist(kproject).card_id
    _settle(fake_trello, card_id)
    _observe(kproject)
    return card_id


def _user_ticks(project, fake, *names):
    checklist = _codex_checklist(project)
    for item in fake.state['checklists'][checklist.id]['checkItems']:
        item['state'] = 'complete' if item['name'] in names else 'incomplete'


def _fix_settings(project):
    return doctor.settings_checks(project, fix=True, online=True)


@pytest.mark.parametrize('previous', ['listed', 'fresh', 'withdrawn'])
def test_doctor_replaces_withdrawn_tick(kproject, fake_trello, retick_board, previous):
    card_id = retick_board
    checklist = _codex_checklist(kproject)
    _user_ticks(kproject, fake_trello, WITHDRAWN)
    target = SEED
    if previous == 'listed':
        _user_ticks(kproject, fake_trello, LISTED)
        _observe(kproject)
        boardsettings.drain_actions(kproject)
        _user_ticks(kproject, fake_trello, WITHDRAWN)
        target = 'other  ·  low'
        next(item for item in fake_trello.state['checklists'][checklist.id]['checkItems']
             if item['name'] == LISTED)['name'] = target
    elif previous == 'fresh':
        (kproject.paths.kankan_dir / 'board-settings.json').unlink()
        seed_item = next(item for item in checklist.items if item.name == SEED)
        kproject.trello.delete_check_item(checklist.id, seed_item.id, card_id=card_id)
    else:
        _observe(kproject)
        boardsettings.drain_actions(kproject)
    initial_comments = {comment.id for comment in kproject.trello.comments(card_id)}
    _models(kproject, include_withdrawn=False)
    _settle(fake_trello, card_id)
    _observe(kproject)
    boardsettings.drain_actions(kproject)
    assert kproject.cfg.label_error in kproject.trello.card(card_id).label_ids
    if previous == 'listed':
        fake_trello.inject('POST', f'/1/cards/{card_id}/actions/comments$', 'late_success')

    reports = [check.detail for check in _fix_settings(kproject) if 'no longer offered; ticked' in check.detail]
    assert _ticks(kproject) == [target]
    assert WITHDRAWN not in [item.name for item in _codex_checklist(kproject).items]
    if previous == 'fresh':
        assert next(item.pos for item in _codex_checklist(kproject).items if item.name == SEED) == 1024
    prefix = f'codex: `{WITHDRAWN}` is no longer offered; ticked'
    if previous == 'withdrawn':
        assert len(reports) == 1
        assert reports[0].startswith(f'{prefix} the seed `{SEED}` from ')
        assert reports[0].endswith('/.config/kankan/agents.json')
    else:
        canonical = LISTED if previous == 'listed' else SEED
        assert reports == [f'{prefix} `{canonical}`, the value in force']

    _settle(fake_trello, card_id)
    assert not any('no longer offered; ticked' in check.detail for check in _fix_settings(kproject))
    assert kproject.cfg.label_error not in kproject.trello.card(card_id).label_ids
    state = boardconfig.load(kproject.paths)
    assert not state.cards[card_id]['invalid']
    assert state.settings['implementation']['value']['codex'] == (
        {'model': 'other', 'effort': 'low'} if previous == 'listed' else {'model': 'gpt-6.1-sol', 'effort': 'high'}
    )
    comments = [comment.text for comment in kproject.trello.comments(card_id) if comment.id not in initial_comments]
    reticks = [comment for comment in comments if 'no longer offered; ticked' in comment]
    assert len(reticks) == 1 and reticks[0].splitlines()[0] == reports[0]
    assert '@' not in reticks[0]
    applied = [comment for comment in comments if comment.startswith('applied:')]
    if previous == 'withdrawn':
        assert len(applied) == 1 and 'codex retired/medium' in applied[0] and 'codex gpt-6.1-sol/high' in applied[0]
    else:
        assert not applied


@pytest.mark.parametrize('selected, remaining, invalid', [
    ((), [], True),
    ((SEED, LISTED), [SEED, LISTED], True),
    ((WITHDRAWN, LISTED), [LISTED], False),
])
def test_doctor_does_not_replace_other_tick_choices(kproject, fake_trello, retick_board, selected, remaining, invalid):
    _user_ticks(kproject, fake_trello, *selected)
    _models(kproject, include_withdrawn=False)
    assert not any('no longer offered; ticked' in check.detail for check in _fix_settings(kproject))
    assert _ticks(kproject) == remaining
    assert WITHDRAWN not in [item.name for item in _codex_checklist(kproject).items]
    _settle(fake_trello, retick_board)
    _fix_settings(kproject)
    assert (kproject.cfg.label_error in kproject.trello.card(retick_board).label_ids) == invalid


def test_doctor_resumes_after_tick_before_deletion(kproject, fake_trello, retick_board, monkeypatch):
    _user_ticks(kproject, fake_trello, WITHDRAWN)
    checklist = _codex_checklist(kproject)
    second = kproject.trello.create_check_item(checklist.id, 'retired · high', True, 4096, card_id=retick_board)
    _models(kproject, include_withdrawn=False)

    def interrupt(*args, **kwargs):
        raise RuntimeError('interrupted before deletion')

    with monkeypatch.context() as scoped:
        scoped.setattr(type(kproject.trello), 'delete_check_item', interrupt)
        with pytest.raises(RuntimeError, match='interrupted before deletion'):
            _fix_settings(kproject)
    assert _ticks(kproject) == [SEED, WITHDRAWN, second.name]
    assert not any('no longer offered; ticked' in check.detail for check in _fix_settings(kproject))
    assert _ticks(kproject) == [SEED]
    _settle(fake_trello, retick_board)
    _fix_settings(kproject)
    assert not boardconfig.load(kproject.paths).settings['implementation']['invalid']
    comments = kproject.trello.comments(retick_board)
    repair_comments = [comment.text for comment in comments if 'no longer offered; ticked' in comment.text]
    withdrawn_ids = [item.id for item in checklist.items if item.name == WITHDRAWN]
    assert len(withdrawn_ids) == 1
    assert len(repair_comments) == 2
    for item_id in (withdrawn_ids[0], second.id):
        assert any(text.endswith(f'`kankan:retick-{retick_board}-{checklist.id}-{item_id}`') for text in repair_comments)
