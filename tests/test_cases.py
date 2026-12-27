"""Case catalog, query, comparison and validation tests.

Fixtures are synthetic/test-only; they prove code behaviour and do not represent
real fund cases or verified financial results.
"""
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cases as cases_mod


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(cases_mod.router)
    with TestClient(app) as test_client:
        yield test_client


def valid_source(source_id='src-test-001', review_status='APPROVED'):
    return {'source_id': source_id, 'title': '测试来源', 'publisher': None, 'url': None, 'retrieved_at': '2026-09-27',
            'published': None, 'material_type': 'SYNTHETIC_SAMPLE', 'license': '项目自制测试', 'original_locator': 'test',
            'usable_for': ['DEV_CHECK'], 'review_status': review_status, 'return_reason': None}


def valid_case(case_id='case-test-001', source_id='src-test-001', **overrides):
    case = {'case_id': case_id, 'version': '1.0.0', 'market': 'CN', 'subject': '测试案例', 'object_type': 'SYNTHETIC_FIXTURE',
            'material_type': 'SYNTHETIC_SAMPLE', 'currency': 'CNY', 'period': {'start': '2024-01-02', 'end': '2024-12-31'},
            'source_id': source_id, 'known_fields': {'strategy_category': '测试'}, 'unknown_fields': ['realized_return'],
            'limitations': '仅供测试，不代表真实对象。', 'review_status': 'REVIEWED', 'return_reason': None}
    case.update(overrides)
    return case


def valid_review(**overrides):
    return {'review_id': 'r1', 'target_type': 'CASE', 'target': 'case-test-001', 'submitter_role': 'test',
            'decision': 'ACCEPTED', 'locator': 'test', 'purpose': 'PRE_PLAN,POST_RUN_LEARNING',
            'received_at': '2024-01-02', 'available_from': '2024-01-02', 'license': '项目自制测试', **overrides}


@pytest.fixture
def reviewed_catalog(monkeypatch):
    case = valid_case(object_type='TEACHING_STRATEGY', material_type='AUTHORED_LESSON')
    source = dict(valid_source(), material_type='AUTHORED_LESSON', usable_for=['F1', 'F2', 'F4'])
    review = valid_review()
    monkeypatch.setattr(cases_mod, 'CASES', [case])
    monkeypatch.setattr(cases_mod, 'SOURCES', {source['source_id']: source})
    monkeypatch.setattr(cases_mod, '_REVIEWS_DOC', {'review_log_version': '1.0.0', 'records': [review], 'queue': []})
    return case, source, review


def write_catalog(tmp_path, cases_doc, sources_doc, reviews_doc=None):
    base = Path(tmp_path)
    (base / 'cases').mkdir(parents=True, exist_ok=True)
    (base / 'cases' / 'cases.json').write_text(json.dumps(cases_doc, ensure_ascii=False), encoding='utf-8')
    (base / 'cases' / 'sources.json').write_text(json.dumps(sources_doc, ensure_ascii=False), encoding='utf-8')
    if reviews_doc is not None:
        (base / 'reviews').mkdir(parents=True, exist_ok=True)
        (base / 'reviews' / 'reviews.json').write_text(json.dumps(reviews_doc, ensure_ascii=False), encoding='utf-8')
    return base


def test_catalog_loads_and_distinguishes_object_types():
    types_seen = {case['object_type'] for case in cases_mod.CASES}
    assert cases_mod.OBJECT_TYPES[0] in types_seen
    assert cases_mod.OBJECT_TYPES[1] in types_seen
    assert cases_mod.OBJECT_TYPES[2] in types_seen
    for case in cases_mod.CASES:
        assert case['case_id'] and case['version'] and case['source_id']


def test_list_filters_by_market():
    cn = cases_mod.list_cases(market='CN')
    assert cn and all(row['market'] == 'CN' for row in cn)
    us = cases_mod.list_cases(market='US')
    assert us and all(row['market'] == 'US' for row in us)


def test_list_excludes_unreviewed_by_default_and_flags_pending():
    default_ids = {row['case_id'] for row in cases_mod.list_cases()}
    assert 'case-real-cn-pending' not in default_ids
    assert all(not row['needs_review'] for row in cases_mod.list_cases())
    pending = cases_mod.list_cases(include_pending=True)
    pending_row = next(row for row in pending if row['case_id'] == 'case-real-cn-pending')
    assert pending_row['needs_review'] is True


def test_explanation_view_never_returns_pending_even_when_included():
    formal = cases_mod.list_cases(include_pending=True, for_explanation=True)
    assert all(not row['needs_review'] and row['explanation_purposes'] for row in formal)
    assert 'case-real-cn-pending' not in {row['case_id'] for row in formal}
    for case_id in ('case-fixture-cn-01', 'case-authored-cn-01'):
        assert case_id not in {row['case_id'] for row in formal}
        assert cases_mod.get_case(case_id)['explanation_purposes'] == []
        with pytest.raises(cases_mod.CasePermissionError):
            cases_mod.get_case(case_id, include_pending=True, for_explanation=True)


def test_http_formal_explanation_checks_matching_review_and_source(client, reviewed_catalog):
    case, source, review = reviewed_catalog
    url = '/api/catalog/cases'
    params = {'for_explanation': True, 'include_pending': True}
    detail_url = f"{url}/{case['case_id']}"
    assert client.get(url, params=params).json()['cases'][0]['case_id'] == case['case_id']
    source['usable_for'] = ['F4']
    assert client.get(detail_url, params=params).json()['case']['explanation_purposes'] == ['POST_RUN_LEARNING']
    review['purpose'] = 'PRE_PLAN'
    assert client.get(url, params=params).json()['cases'] == []
    assert client.get(detail_url, params=params).status_code == 403


def test_http_selected_purpose_cannot_fall_back_to_another_stage(client, reviewed_catalog):
    case, source, review = reviewed_catalog
    url = '/api/catalog/cases'
    detail = f"{url}/{case['case_id']}"
    params = {'for_explanation': True, 'purpose': 'PRE_PLAN', 'analysis_as_of': '2024-12-31'}
    source['retrieved_at'] = review['available_from'] = params['analysis_as_of']
    assert client.get(detail, params=params).json()['case']['explanation_purposes'] == ['PRE_PLAN']
    assert client.get(url, params=params).json()['cases'][0]['explanation_purposes'] == ['PRE_PLAN']
    review['purpose'] = 'POST_RUN_LEARNING'
    assert client.get(detail, params=params).status_code == 403
    assert client.get(url, params=params).json()['cases'] == []
    assert client.get(detail, params=dict(params, for_explanation=False, include_pending=True)).status_code == 403
    assert client.get(detail, params={'purpose': 'POST_RUN_LEARNING'}).status_code == 200
    review['purpose'] = 'PRE_PLAN'
    assert client.get(detail, params={'purpose': 'POST_RUN_LEARNING'}).status_code == 403


@pytest.mark.parametrize('which,changes', [
    (2, {'available_from': '2025-01-01'}), (2, {'available_from': None}),
    (1, {'published': '2025-01-01'}), (1, {'published': 'UNKNOWN'}),
    (0, {'period': {'start': '2024-01-02', 'end': '2025-01-01'}}), (0, {'period': None}),
])
def test_history_excludes_future_or_unknown_information(reviewed_catalog, which, changes):
    case, source, _ = reviewed_catalog
    source['retrieved_at'] = '2024-01-02'
    reviewed_catalog[which].update(changes)
    params = {'purpose': 'PRE_PLAN', 'analysis_as_of': '2024-12-31'}
    assert not cases_mod.list_cases(**params)
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case(case['case_id'], **params)


@pytest.mark.parametrize('params', [
    {'purpose': 'DEVELOPMENT_REFERENCE'}, {'purpose': 'UNKNOWN'}, {'purpose': 'PRE_PLAN'},
    {'purpose': 'PRE_PLAN', 'analysis_as_of': '2024-02-30'},
    {'purpose': 'PRE_PLAN', 'analysis_as_of': '9999-12-31'},
    {'purpose': 'POST_RUN_LEARNING', 'analysis_as_of': 'UNKNOWN'},
])
def test_invalid_explanation_context_is_rejected(client, reviewed_catalog, params):
    url = '/api/catalog/cases'
    assert client.get(url, params=params).status_code == 422
    assert client.get(f"{url}/case-test-001", params=params).status_code == 422
    with pytest.raises(cases_mod.CaseError):
        cases_mod.list_cases(**params)


def test_file_review_can_limit_a_case_approval(reviewed_catalog):
    case, source, _ = reviewed_catalog
    source['original_locator'] = 'content/cases/cases.json'
    record = valid_review(review_id='r2', target_type='AUTHORED_CONTENT', target=source['original_locator'],
                          purpose='PRE_PLAN')
    cases_mod._REVIEWS_DOC['records'].append(record)
    assert cases_mod.get_case(case['case_id'], for_explanation=True)['explanation_purposes'] == ['PRE_PLAN']
    record['purpose'] = 'DEVELOPMENT_REFERENCE'
    assert not cases_mod.list_cases(for_explanation=True)


def test_case_cannot_borrow_lesson_file_approval(monkeypatch):
    source = cases_mod.SOURCES['src-authored-case-cn']
    monkeypatch.setitem(source, 'original_locator', 'content/lessons/lessons.json')
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case('case-authored-cn-01', for_explanation=True)


@pytest.mark.parametrize('which,changes', [
    (0, {'review_status': 'UNREVIEWED'}), (0, {'object_type': 'SYNTHETIC_FIXTURE'}),
    (1, {'review_status': 'AWAITING_SOURCE'}), (1, {'review_status': 'REJECTED'}),
    (1, {'license': None}), (1, {'usable_for': ['DEV_CHECK']}), (1, {'material_type': 'SYNTHETIC_SAMPLE'}),
    (2, {'decision': 'RETURNED'}), (2, {'target': 'other'}), (2, {'purpose': 'DEVELOPMENT_REFERENCE'}),
    (2, {'available_from': '9999-12-31'}),
])
def test_formal_explanation_requires_all_approvals(reviewed_catalog, which, changes):
    reviewed_catalog[which].update(changes)
    assert cases_mod.list_cases(include_pending=True, for_explanation=True) == []
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case('case-test-001', include_pending=True, for_explanation=True)


def test_source_withdrawal_blocks_case_and_comparison(reviewed_catalog):
    case, source, _ = reviewed_catalog
    source['review_status'] = 'REJECTED'
    assert not cases_mod.list_cases(include_pending=True)
    assert not cases_mod.sources_list()
    assert all(not row['total'] for row in cases_mod.markets_summary())
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.compare_cases(case['case_id'], case['case_id'], include_pending=True)
    cases_mod.SOURCES.clear()
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case(case['case_id'], for_explanation=True)


def test_case_detail_binds_version_and_source():
    detail = cases_mod.get_case('case-authored-cn-01')
    assert detail['version_binding'] == {'case_id': 'case-authored-cn-01', 'version': '1.0.0',
                                         'source_id': 'src-authored-case-cn', 'source_registered': True}
    assert detail['source']['source_id'] == 'src-authored-case-cn'
    assert 'realized_return' in detail['unknown_fields']
    assert detail['known_fields'] and detail['limitations']


def test_unknown_case_raises_not_found():
    with pytest.raises(cases_mod.CaseNotFound):
        cases_mod.get_case('case-does-not-exist')


def test_rejected_case_denied_even_with_pending():
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case('case-real-us-rejected')
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case('case-real-us-rejected', include_pending=True)


def test_pending_case_not_for_formal_explanation():
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case('case-real-cn-pending')
    with pytest.raises(cases_mod.CasePermissionError):
        cases_mod.get_case('case-real-cn-pending', for_explanation=True)
    assert cases_mod.get_case('case-real-cn-pending', include_pending=True)['needs_review'] is True


def test_compare_returns_comparable_descriptive_fields():
    result = cases_mod.compare_cases('case-authored-cn-01', 'case-fixture-cn-01')
    fields = {row['field'] for row in result['comparable']}
    assert {'market', 'currency', 'strategy_category', 'fee_model'} <= fields
    assert result['incomparable'] == []


def test_compare_currency_mismatch_is_incomparable():
    result = cases_mod.compare_cases('case-authored-cn-01', 'case-authored-us-01')
    reasons = {row['reason'] for row in result['incomparable']}
    assert 'CURRENCY_MISMATCH' in reasons
    amounts = [row for row in result['comparable'] if row['field'] in cases_mod.AMOUNT_FIELDS]
    assert amounts == []


def test_compare_period_mismatch_is_incomparable():
    result = cases_mod.compare_cases('case-authored-us-01', 'case-authored-us-02')
    reasons = {row['reason'] for row in result['incomparable']}
    assert 'PERIOD_MISMATCH' in reasons


def test_compare_missing_source_is_incomparable():
    result = cases_mod.compare_cases('case-real-cn-pending', 'case-real-us-pending', include_pending=True)
    reasons = {row['reason'] for row in result['incomparable']}
    assert 'SOURCE_UNRESOLVED' in reasons


def test_compare_ignores_unverified_values_and_missing_period(reviewed_catalog):
    case, source, _ = reviewed_catalog
    case['known_fields'].update(fund_net_value=10, realized_return=3)
    case['unknown_fields'] = []
    cases_mod.CASES.append(dict(case, case_id='second', period=None))
    result = cases_mod.compare_cases(case['case_id'], 'second')
    assert 'PERIOD_UNKNOWN' in {r['reason'] for r in result['incomparable']}
    assert not set(cases_mod.AMOUNT_FIELDS) & {row['field'] for row in result['comparable']}
    source['review_status'] = 'AWAITING_SOURCE'
    assert not cases_mod.list_cases()
    result = cases_mod.compare_cases(case['case_id'], 'second', include_pending=True)
    assert result['left']['needs_review'] and result['right']['needs_review']
    assert all(row['field'] in cases_mod.TOP_LEVEL_FIELDS for row in result['comparable'])


def test_comparison_does_not_substitute_catalog_numbers_for_engine_metrics(reviewed_catalog):
    case, _, _ = reviewed_catalog
    case.update(known_fields={'strategy_category': 'UNKNOWN', 'realized_return': 123}, unknown_fields=[])
    cases_mod.CASES.append(dict(case, case_id='second'))
    result = cases_mod.compare_cases(case['case_id'], 'second')
    assert {'strategy_category', 'realized_return'}.isdisjoint(row['field'] for row in result['comparable'])
    assert any(row['field'] == 'strategy_category' for row in result['unknown'])
    assert any(row['field'] == 'realized_return' and row['reason'] == 'EXTERNAL_NOT_IMPLEMENTED'
               for row in result['incomparable'])


def test_compare_unknown_fields_are_not_filled():
    result = cases_mod.compare_cases('case-authored-cn-01', 'case-fixture-cn-01')
    unknown_fields = {(row['field'], row['side']) for row in result['unknown']}
    assert ('realized_return', 'left') in unknown_fields
    assert ('fund_net_value', 'right') in unknown_fields


def test_compare_never_returns_computed_metrics():
    result = cases_mod.compare_cases('case-authored-cn-01', 'case-authored-us-01')
    blob = json.dumps(result, ensure_ascii=False)
    assert 'total_return' not in blob and 'ending' not in blob
    assert result['metric_reference']['provider'] == 'yu-wei'
    assert result['metric_reference']['status'] != 'DONE'


def test_compare_rejects_unknown_case():
    with pytest.raises(cases_mod.CaseNotFound):
        cases_mod.compare_cases('case-authored-cn-01', 'nope')


def test_validate_case_missing_required_field():
    bad = valid_case()
    bad.pop('subject')
    with pytest.raises(cases_mod.CaseError) as exc:
        cases_mod.validate_case(bad, {'src-test-001'})
    assert any('subject' in reason for reason in exc.value.reasons)


def test_validate_case_duplicate_id():
    seen = set()
    cases_mod.validate_case(valid_case(), {'src-test-001'}, seen)
    with pytest.raises(cases_mod.CaseError) as exc:
        cases_mod.validate_case(valid_case(), {'src-test-001'}, seen)
    assert any('重复' in reason for reason in exc.value.reasons)


def test_validate_case_market_currency_and_version():
    for overrides in ({'market': 'JP'}, {'currency': 'USD'}, {'version': '1.0'},
                      {'object_type': 'FUND'}, {'review_status': 'MAYBE'}):
        with pytest.raises(cases_mod.CaseError):
            cases_mod.validate_case(valid_case(**overrides), {'src-test-001'})


def test_validate_case_future_period_and_overlap():
    from datetime import date, timedelta
    future = (date.today() + timedelta(days=30)).isoformat()
    with pytest.raises(cases_mod.CaseError):
        cases_mod.validate_case(valid_case(period={'start': '2024-01-02', 'end': future}), {'src-test-001'})
    with pytest.raises(cases_mod.CaseError):
        cases_mod.validate_case(valid_case(known_fields={'realized_return': 'x'}, unknown_fields=['realized_return']), {'src-test-001'})


def test_validate_case_rejects_unregistered_source():
    with pytest.raises(cases_mod.CaseError) as exc:
        cases_mod.validate_case(valid_case(source_id='src-missing'), {'src-test-001'})
    assert any('未登记的来源' in reason for reason in exc.value.reasons)


def test_client_approval_cannot_override_server_review():
    payload = valid_case(case_id='case-new-001', source_id='src-dev-fixture', review_status='REVIEWED', approved=True, accepted=True)
    result = cases_mod.validate_submission(payload)
    assert result['valid'] is True
    assert result['normalized']['review_status'] == 'UNREVIEWED'
    assert 'approved' not in result['normalized'] and 'accepted' not in result['normalized']
    assert len(result['warnings']) == 3


def test_validate_submission_reports_reasons():
    payload = valid_case(case_id='case-new-002')
    payload['market'] = 'JP'
    result = cases_mod.validate_submission(payload)
    assert result['valid'] is False and result['reasons']


def test_validate_reviews_requires_locator_for_accepted():
    for record, missing in ((valid_review(locator=None), 'locator'), (valid_review(decision='RETURNED'), 'reason')):
        with pytest.raises(cases_mod.CaseError) as exc:
            cases_mod.validate_reviews({'review_log_version': '1.0.0', 'records': [record], 'queue': []})
        assert any(missing in reason for reason in exc.value.reasons)


def test_review_validation_rejects_invalid_or_duplicate_records():
    doc = {'review_log_version': '1.0.0', 'records': [valid_review()], 'queue': []}
    ids = {'case-test-001'}
    assert cases_mod.validate_reviews(doc, ids)
    for changes in ({'target': []}, {'target': 'unknown'}, {'decision': {}}, {'purpose': 'UNKNOWN'},
                    {'license': 1}, {'locator': ' '}, {'available_from': '2024-02-30'}, {'received_at': []},
                    {'decision': 'RETURNED', 'reason': ' '}):
        with pytest.raises(cases_mod.CaseError):
            cases_mod.validate_reviews(dict(doc, records=[valid_review(**changes)]), ids)
    with pytest.raises(cases_mod.CaseError):
        cases_mod.validate_reviews(dict(doc, records=[valid_review(), valid_review()]), ids)
    with pytest.raises(cases_mod.CaseError):
        cases_mod.validate_reviews(dict(doc, queue=[[]]), ids)


def test_validate_sources_and_bindings():
    doc = {'catalog_version': '1.0.0', 'cases': [valid_case()]}
    for changes in ({'license': ' '}, {'usable_for': []}, {'usable_for': [[]]}, {'usable_for': ['UNKNOWN']},
                    {'original_locator': None}, {'material_type': 'AUTHORED_LESSON'}):
        with pytest.raises(cases_mod.CaseError):
            cases_mod.validate_cases(doc, {'registry_version': '1.0.0', 'sources': [dict(valid_source(), **changes)]})
    for invalid in (None, {}, {'sources': 42}):
        with pytest.raises(cases_mod.CaseError):
            cases_mod.validate_cases(doc, invalid)


def test_load_catalog_rejects_bad_temp_files(tmp_path):
    write_catalog(tmp_path, {'catalog_version': '1.0.0', 'cases': [valid_case()]},
                  {'registry_version': '1.0.0', 'sources': [valid_source()]})
    cases_doc, sources_doc = cases_mod.load_catalog(tmp_path)
    assert cases_doc['cases'][0]['case_id'] == 'case-test-001'
    bad = valid_case()
    del bad['limitations']
    write_catalog(tmp_path, {'catalog_version': '1.0.0', 'cases': [bad]},
                  {'registry_version': '1.0.0', 'sources': [valid_source()]})
    with pytest.raises(cases_mod.CaseError):
        cases_mod.load_catalog(tmp_path)


def test_review_records_and_queue_exposed():
    data = cases_mod.review_records()
    assert data['records'] and data['queue']
    assert any(record['decision'] == 'RETURNED' for record in data['records'])
    assert all(item['status'] == 'AWAITING_SUBMISSION' for item in data['queue'])


def test_http_cases_list_and_filter(client):
    body = client.get('/api/catalog/cases', params={'market': 'CN'}).json()
    assert body['cases'] and all(row['market'] == 'CN' for row in body['cases'])
    assert client.get('/api/catalog/cases', params={'market': 'XX'}).status_code == 422


def test_http_case_detail_not_found_and_forbidden(client):
    ok = client.get('/api/catalog/cases/case-authored-cn-01')
    assert ok.status_code == 200 and ok.json()['case']['version'] == '1.0.0'
    assert client.get('/api/catalog/cases/case-missing').status_code == 404
    assert client.get('/api/catalog/cases/case-real-us-rejected').status_code == 403


def test_http_compare_and_metadata(client):
    result = client.get('/api/catalog/compare', params={'left': 'case-authored-cn-01', 'right': 'case-authored-us-01'}).json()
    assert any(row['reason'] == 'CURRENCY_MISMATCH' for row in result['incomparable'])
    assert client.get('/api/catalog/compare', params={'left': 'case-authored-cn-01', 'right': 'x'}).status_code == 404
    assert client.get('/api/catalog/markets').status_code == 200
    assert client.get('/api/catalog/sources').status_code == 200
    assert client.get('/api/catalog/reviews').status_code == 200


def test_http_validate_case_ignores_client_approval(client):
    payload = valid_case(case_id='case-http-001', source_id='src-dev-fixture', approved=True)
    body = client.post('/api/catalog/validate/case', json=payload).json()
    assert body['valid'] is True
    assert body['normalized']['review_status'] == 'UNREVIEWED'
    assert body['warnings']
    bad = valid_case(case_id='case-http-002', market='JP')
    assert client.post('/api/catalog/validate/case', json=bad).json()['valid'] is False


@pytest.mark.parametrize('version', ['1.2.3', '001.02.000', '１２.٣.٤'])
def test_http_validate_case_preserves_decimal_version(client, version):
    payload = valid_case(source_id='src-dev-fixture', version=version)
    result = client.post('/api/catalog/validate/case', json=payload)
    assert result.status_code == 200
    body = result.json()
    assert body['valid'] is True and body['normalized']['version'] == version


@pytest.mark.parametrize('version', [
    '', '1.2', '1.2.3.4', '.2.3', '1..3', '1.2.', ' 1.2.3', '1.2.3\n',
    '1.2.3-beta', '1.².3', '1．2．3', None, 123, ['1', '2', '3'],
])
def test_http_validate_case_rejects_invalid_version(client, version):
    payload = valid_case(source_id='src-dev-fixture', version=version)
    result = client.post('/api/catalog/validate/case', json=payload)
    assert result.status_code == 200
    body = result.json()
    assert body['valid'] is False
    assert body['reasons'] == ['字段 version 必须是形如 1.0.0 的版本号']


def test_http_validate_case_reports_type_errors(client):
    url = '/api/catalog/validate/case'
    payload = valid_case(source_id='src-dev-fixture')
    for key, value in (('market', []), ('market', {}), ('object_type', {}), ('material_type', 1),
                       ('source_id', []), ('period', []), ('period', {'start': 20240101, 'end': 20240102}),
                       ('period', {'start': '2024-02-30', 'end': '2024-03-01'})):
        result = client.post(url, json={**payload, key: value})
        assert result.status_code == 200
        assert not result.json()['valid'] and result.json()['reasons']
    result = client.post(url, json=dict(payload, review_status={}, source={'review_status': 'APPROVED'})).json()
    assert result['normalized']['review_status'] == 'UNREVIEWED'
    assert 'source' not in result['normalized'] and result['warnings']
    assert client.post(url, json=[]).status_code == 422
