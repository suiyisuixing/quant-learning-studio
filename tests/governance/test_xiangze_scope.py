"""Exercise the deployed Xiangze policy with local metadata only."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_pr_scope import ScopeError, evaluate


PLAN = 'plans/xiangze-zhu/PLAN.md'
APPROVED_PLAN = '6b375e5320753875bc4d562e280c016552ed2714'
APPROVED_FILES = {
    'app/cases.py',
    'app/content.py',
    'content/cases/README.md',
    'content/cases/cases.json',
    'content/cases/sources.json',
    'content/glossary/README.md',
    'content/glossary/glossary.json',
    'content/lessons/README.md',
    'content/lessons/lessons.json',
    'content/reviews/README.md',
    'content/reviews/reviews.json',
    'evidence/xiangze-zhu/DELIVERY.md',
    'evidence/xiangze-zhu/INTERFACE_REQUEST.md',
    'evidence/xiangze-zhu/README.md',
    'evidence/xiangze-zhu/http-smoke.txt',
    'evidence/xiangze-zhu/test-run.txt',
    'tests/test_cases.py',
    'tests/test_content.py',
}


class XiangzeScopeTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((ROOT / '.github/team-policy.json').read_text(encoding='utf-8'))
        self.member = next(m for m in self.policy['members'] if m['role'] == 'xiangze-zhu')
        self.author = {k: self.member[k] for k in ('id', 'login')}

    def check(self, *paths, sha=APPROVED_PLAN):
        changes = [{'filename': p, 'status': 'modified'} for p in paths]
        return evaluate(self.policy, self.author, changes, len(changes), sha)

    def test_exact_implementation_files(self):
        self.assertTrue(self.member['scope_active'])
        self.assertTrue(self.member['plan_scope_active'])
        self.assertFalse(self.member['direct_upstream_write'])
        self.assertEqual(self.member['submission_mode'], 'FORK_PR')
        approval = self.member['implementation_approval']
        self.assertEqual(approval['approved_by'], self.policy['owner']['id'])
        self.assertEqual(approval['plan_blob_sha'], APPROVED_PLAN)
        self.assertCountEqual(approval['approved_paths'], APPROVED_FILES)
        self.assertIn('within the exact approved PLAN', self.check(*sorted(APPROVED_FILES)))

    def test_plan_changes_stay_separate_and_invalidate_prior_approval(self):
        self.assertIn('PLAN-only', self.check(PLAN, sha=None))
        with self.assertRaises(ScopeError):
            self.check(PLAN, 'app/content.py')
        for sha in (None, '0' * 40):
            with self.subTest(sha=sha), self.assertRaises(ScopeError):
                self.check('app/cases.py', sha=sha)

    def test_siblings_other_roles_and_shared_files_stay_outside_scope(self):
        for path in ('content/cases/extra.json', 'evidence/xiangze-zhu/new.md',
                     'app/main.py', 'plans/yu-wei/PLAN.md', '.github/team-policy.json',
                     'scripts/check_pr_scope.py', 'tests/test_content.py.bak'):
            with self.subTest(path=path), self.assertRaises(ScopeError):
                self.check('app/content.py', path)

    def test_rename_checks_both_paths(self):
        for a, b in (('app/main.py', 'app/cases.py'), ('app/cases.py', 'app/main.py')):
            change = {'status': 'renamed', 'previous_filename': a, 'filename': b}
            with self.subTest(a=a), self.assertRaises(ScopeError):
                evaluate(self.policy, self.author, [change], 1, APPROVED_PLAN)

    def test_unregistered_id_does_not_inherit_the_scope(self):
        self.author['id'] = 900000099
        with self.assertRaises(ScopeError):
            self.check('app/content.py')
