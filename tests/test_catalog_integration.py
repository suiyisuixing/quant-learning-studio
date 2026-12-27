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
