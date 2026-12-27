"""Check catalog registration and access through the main application."""
import secrets

import pytest
from fastapi.testclient import TestClient

from app import cases, content, main


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('QLAB_DB', str(tmp_path / 'catalog.sqlite'))
    for name in ('QLAB_AI_KEY', 'QLAB_CN_TOKEN', 'QLAB_US_KEY'):
        monkeypatch.delenv(name, raising=False)
    main.RATE.clear()
    main.initialize()
    with TestClient(main.app) as browser:
        yield browser


def register(client):
    response = client.post('/api/auth/register', json={
        'email': secrets.token_hex(8) + '@example.invalid',
        'password': secrets.token_urlsafe(20),
        'name': '目录测试',
    })
    assert response.status_code == 201
    return {'X-CSRF-Token': response.json()['csrf']}


def test_catalog_endpoints_share_the_application_session(client):
    paths = ['lessons', 'lessons/risk', 'glossary', 'metadata', 'cases',
             'cases/case-authored-cn-01', 'markets', 'sources', 'reviews',
             'compare?left=case-authored-cn-01&right=case-authored-us-01']
    for path in paths:
        assert client.get('/api/catalog/' + path).status_code == 401
    for path in ('validate', 'validate/case'):
        assert client.post('/api/catalog/' + path, json={}).status_code == 401
    csrf = register(client)
    for path in paths:
        result = client.get('/api/catalog/' + path)
        assert result.status_code == 200, (path, result.text)
        assert result.headers['cache-control'] == 'no-store'
    for path in ('validate', 'validate/case'):
        uri = '/api/catalog/' + path
        assert client.post(uri, json={}).status_code == 403
        assert client.post(uri, json={}, headers=csrf).json()['valid'] is False
    assert client.get('/api/catalog/not-a-route').status_code == 404
    assert client.post('/api/auth/logout', headers=csrf).status_code == 200
    assert client.get('/api/catalog/metadata').status_code == 401


def test_catalog_does_not_bypass_grading_or_expose_private_cases(client):
    csrf = register(client)
    lessons = client.get('/api/lessons').json()
    assert lessons == client.get('/api/catalog/lessons').json()['lessons']
    assert client.get('/api/dashboard').json()['lesson_total'] == len(lessons) > 0
    for row in lessons:
        detail = client.get('/api/catalog/lessons/' + row['id'], params={'include_answer': True})
        assert detail.json()['lesson'] == row
        assert {'answer', 'explanation'}.isdisjoint(row)
    submission = {'lesson_id': 'risk', 'answer': 1}
    assert client.post('/api/lessons/answer', json=submission).status_code == 403
    result = client.post('/api/lessons/answer', json=submission, headers=csrf).json()
    assert result['correct'] and result['explanation']
    assert client.get('/api/cases').json() == []
    assert client.get('/api/catalog/cases').json()['cases']
    formal = client.get('/api/catalog/cases?for_explanation=true').json()['cases']
    assert not any(row['case_id'].startswith('case-fixture-') for row in formal)
    assert client.get('/api/catalog/cases?purpose=PRE_PLAN').status_code == 422
    assert client.get('/api/catalog/cases/case-real-us-rejected?include_pending=true').status_code == 403
    assert client.get('/api/cases').json() == []


def test_answer_range_matches_the_current_lesson(client, monkeypatch):
    csrf = register(client)
    lesson = dict(content.LESSONS[0], options=['A', 'B', 'C', 'D'], answer=3)
    monkeypatch.setattr(content, 'LESSONS', [lesson])
    url = '/api/lessons/answer'
    payload = {'lesson_id': lesson['id'], 'answer': 3}
    response = client.post(url, json=payload, headers=csrf)
    assert response.status_code == 200 and response.json()['correct']
    for invalid in (4, -1, True):
        assert client.post(url, json=dict(payload, answer=invalid), headers=csrf).status_code == 422


def test_withdrawal_hides_both_catalog_and_original_paths(client, monkeypatch):
    csrf = register(client)
    term, definition = next(iter(content.GLOSSARY.items()))
    sample = dict(start='2024-01-01', end='2024-02-01', currency='CNY', data_kind='SYNTHETIC',
                  strategies=[dict(total_return=0, max_drawdown=0, fees=0)] * 3)
    assert definition in main.rule_explanation(sample, term)
    result = client.post('/api/lessons/answer', json={'lesson_id': 'risk', 'answer': 1}, headers=csrf)
    assert result.json()['correct'] and 'risk' in client.get('/api/dashboard').json()['passed']
    for record in cases.review_records()['records']:
        if record.get('target_type') == 'AUTHORED_CONTENT':
            monkeypatch.setitem(record, 'decision', 'RETURNED')
    assert client.get('/api/lessons').json() == []
    summary = client.get('/api/dashboard').json()
    assert summary['lesson_total'] == 0 and summary['passed'] == []
    assert client.get('/api/catalog/lessons').json()['lessons'] == []
    assert client.get('/api/catalog/glossary').json()['terms'] == []
    assert client.get('/api/catalog/lessons/risk').status_code == 404
    assert client.post('/api/lessons/answer', json={'lesson_id': 'risk', 'answer': 1},
                       headers=csrf).status_code == 404
    assert definition not in main.rule_explanation(sample, term)


@pytest.fixture
def history(client):
    csrf = register(client)
    experiment = client.post('/api/experiments', headers=csrf,
                             json={'client_key': secrets.token_hex(8)}).json()
    chat = client.post('/api/tutor', headers=csrf, json={
        'experiment_id': experiment['id'], 'question': '请解释最大回撤和多因子',
    }).json()
    report = client.post('/api/reports', headers=csrf, json={
        'experiment_id': experiment['id'], 'chat_id': chat['id'], 'reflection': '保留我的反思',
    }).json()
    assert content.GLOSSARY['最大回撤'] in report['payload']['chat']['text']
    return csrf, chat, report


def test_withdrawal_filters_history_and_downloads_without_overwriting_snapshots(client, history, monkeypatch):
    csrf, chat, report = history
    definition = content.GLOSSARY['最大回撤']
    chat_url = '/api/chats/' + chat['id']
    report_url = '/api/reports/' + report['id']
    with monkeypatch.context() as revoked:
        for record in cases.review_records()['records']:
            if record['target'] == 'content/glossary/glossary.json':
                revoked.setitem(record, 'decision', 'RETURNED')
        paths = [chat_url, report_url, '/api/me/export']
        paths.extend(report_url + '/download?format=' + fmt for fmt in ('md', 'html', 'json'))
        responses = {path: client.get(path) for path in paths}
        assert all(response.status_code == 200 for response in responses.values())
        assert not [path for path, response in responses.items() if definition in response.text]
        assert all('撤回' in response.text for response in responses.values())
        public = responses[chat_url].json()['payload']
        assert public['question'] == chat['payload']['question']
        assert public['sources'] == chat['payload']['sources']
        assert public['text'].split('\n\n')[0] == chat['payload']['text'].split('\n\n')[0]
        saved = responses[report_url].json()['payload']
        assert saved['chat'] == public and saved['reflection'] == '保留我的反思'
        assert saved['experiment'] == report['payload']['experiment']
        new_report = client.post('/api/reports', headers=csrf, json={
            'experiment_id': public['experiment_id'], 'chat_id': chat['id'],
        }).json()
        assert new_report['payload']['chat'] == public
    assert client.get(chat_url).json() == chat
    assert client.get(report_url).json() == report
    assert client.get('/api/reports/' + new_report['id']).json()['payload']['chat'] == chat['payload']


def test_export_rechecks_answer_text_but_keeps_original_grade(client, monkeypatch):
    csrf = register(client)
    lesson = content.get_lesson('risk', include_answer=True)
    answer = client.post('/api/lessons/answer', headers=csrf, json={
        'lesson_id': 'risk', 'answer': 1,
    }).json()

    def exported():
        return client.get('/api/me/export').json()['records']['answer'][0]

    original = exported()
    assert original['payload'] == answer and original['title'] == lesson['title']
    for revoked in (True, False):
        with monkeypatch.context() as changed:
            if revoked:
                for record in cases.review_records()['records']:
                    if record['target'] == 'content/lessons/lessons.json':
                        changed.setitem(record, 'decision', 'RETURNED')
            else:
                changed.setattr(content, 'LESSONS', [dict(lesson, title='新标题', explanation='新解析', answer=0)])
            row = exported()
            assert row['id'] == original['id'] and '撤回' in row['title']
            assert '撤回' in row['payload']['explanation']
            assert lesson['title'] not in str(row) and lesson['explanation'] not in str(row)
            assert row['payload'] == dict(answer, explanation=row['payload']['explanation'])
    assert exported() == original


def test_partial_changes_also_protect_legacy_snapshots_and_leave_other_text_alone(client, history, monkeypatch):
    csrf, chat, report = history
    owner = client.get('/api/me').json()['id']
    legacy = {key: chat['payload'][key] for key in ('experiment_id', 'mode', 'text', 'question')}
    assert main.save(owner, 'chat', legacy['question'], legacy)['payload'] == legacy
    main.save(owner, 'report', '旧版报告', dict(report['payload'], chat=legacy))
    unrelated = client.post('/api/tutor', headers=csrf, json={
        'experiment_id': legacy['experiment_id'], 'question': '请解释实验结果',
    }).json()
    model = dict(legacy, mode='LIVE_AI_UNVERIFIED_TEXT', text='模拟模型讲解')
    main.save(owner, 'chat', legacy['question'], model)
    old = content.GLOSSARY['最大回撤']
    kept = content.GLOSSARY['多因子']
    monkeypatch.delitem(content.GLOSSARY, '最大回撤')
    for replacement in (None, '同名的新释义'):
        if replacement:
            monkeypatch.setitem(content.GLOSSARY, '最大回撤', replacement)
        rows = client.get('/api/me/export').json()['records']
        chats = [row['payload'] for row in rows['chat']]
        assert model in chats and unrelated['payload'] in chats
        attached = [row['payload']['chat'] for row in rows['report']]
        cited = [item for item in chats + attached if kept in item['text']]
        assert len(cited) == 4 and all('撤回' in item['text'] for item in cited)
        assert old not in str(rows) and '同名的新释义' not in str(rows)


def test_multiline_quote_is_checked_as_a_unit_and_unknown_legacy_layout_fails_closed(client, history, monkeypatch):
    csrf, chat, _ = history
    term = '测试术语'
    definition = '第一段\n\n第二段\n'
    monkeypatch.setitem(content.GLOSSARY, term, definition)
    result = client.post('/api/tutor', headers=csrf, json={
        'experiment_id': chat['payload']['experiment_id'], 'question': term,
    }).json()
    assert term + '：' + definition + '\n\n当前' in result['payload']['text']
    assert '_quote_ids' not in result['payload']
    owner = client.get('/api/me').json()['id']
    legacy = dict(result['payload'], text=term + '：' + definition + '\n\n不明确的旧格式\n\n结束')
    main.save(owner, 'chat', term, legacy)
    monkeypatch.delitem(content.GLOSSARY, term)
    rows = client.get('/api/me/export').json()['records']['chat']
    affected = [row['payload']['text'] for row in rows if row['title'] == term]
    assert len(affected) == 2
    assert all('撤回' in text and '第一段' not in text and '第二段' not in text for text in affected)
