"""Only GitHub metadata from the configured CI may identify a PR."""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import check_pr_scope as scope


class WorkflowRunScopeTests(unittest.TestCase):
    def setUp(self):
        self.repo = 'team/studio'
        self.run = {
            'event': 'pull_request', 'status': 'completed',
            'path': '.github/workflows/checks.yml',
            'repository': {'full_name': self.repo},
            'head_repository': {'full_name': 'member/studio', 'id': 42},
            'head_sha': 'a' * 40, 'head_branch': 'work/notes&status',
            'pull_requests': [],  # Fork runs can omit PR references.
        }
        self.pr = {
            'number': 7, 'state': 'open',
            'base': {'ref': 'main', 'repo': {'full_name': self.repo}},
            'head': {'sha': self.run['head_sha'], 'ref': self.run['head_branch'],
                     'repo': {'full_name': 'member/studio', 'id': 42}},
        }

    def test_fork_lookup_uses_only_the_matching_open_pr(self):
        with patch.object(scope, 'api', return_value=[self.pr]) as lookup:
            self.assertEqual(scope.workflow_pr(self.run, self.repo, 'test'), 7)
        lookup.assert_called_once()
        path, _ = lookup.call_args.args
        self.assertEqual(urlsplit(path).path, '/repos/team/studio/pulls')
        self.assertEqual(parse_qs(urlsplit(path).query), {
            'state': ['open'], 'base': ['main'], 'per_page': ['2'],
            'head': ['member:work/notes&status'],
        })

    def test_other_triggers_and_incomplete_runs_are_rejected_before_lookup(self):
        for field, value in (
            ('event', 'push'), ('status', 'in_progress'), ('path', 'other.yml'),
            ('repository', {'full_name': 'other/team'}), ('head_sha', ''),
            ('head_repository', None), ('head_branch', ''),
        ):
            with self.subTest(field=field), patch.object(scope, 'api') as lookup:
                with self.assertRaises(scope.ScopeError):
                    scope.workflow_pr({**self.run, field: value}, self.repo, 'test')
                lookup.assert_not_called()

    def test_no_guess_for_closed_retargeted_or_ambiguous_pr(self):
        for rows in ([], [self.pr, self.pr], [{**self.pr, 'state': 'closed'}],
                     [{**self.pr, 'base': {**self.pr['base'], 'ref': 'other'}}]):
            with self.subTest(rows=rows), patch.object(scope, 'api', return_value=rows):
                with self.assertRaises(scope.ScopeError):
                    scope.workflow_pr(self.run, self.repo, 'test')

    def test_stale_head_or_different_source_repository_cannot_bind(self):
        for field, value in (('sha', 'b' * 40), ('ref', 'other'),
                             ('repo', {'full_name': 'member/studio', 'id': 99})):
            pr = copy.deepcopy(self.pr)
            pr['head'][field] = value
            with self.subTest(field=field), patch.object(scope, 'api', return_value=[pr]):
                with self.assertRaises(scope.ScopeError):
                    scope.workflow_pr(self.run, self.repo, 'test')

    def invoke(self, event_name='workflow_run', ref='refs/heads/main'):
        with tempfile.TemporaryDirectory() as directory:
            event_path = Path(directory) / 'event.json'
            event_path.write_text(json.dumps({'workflow_run': self.run, 'number': 999}))
            env = {
                'GITHUB_TOKEN': 'test', 'GITHUB_REPOSITORY': self.repo,
                'GITHUB_SHA': 'c' * 40, 'GITHUB_REF': ref,
                'GITHUB_EVENT_PATH': str(event_path), 'GITHUB_EVENT_NAME': event_name,
            }
            with patch.dict(os.environ, env, clear=True), patch.object(sys, 'argv', ['gate']):
                scope.run()

    def test_only_trusted_default_branch_can_dispatch(self):
        for name, ref in (('pull_request', 'refs/heads/main'),
                          ('workflow_run', 'refs/heads/work'),
                          ('workflow_dispatch', 'refs/heads/work')):
            with self.subTest(event=name), patch.object(scope, 'api') as lookup:
                with self.assertRaises(scope.ScopeError):
                    self.invoke(name, ref)
                lookup.assert_not_called()

    def test_head_changes_after_lookup_do_not_receive_a_status(self):
        changed = copy.deepcopy(self.pr)
        changed['head']['sha'] = 'b' * 40
        with patch.object(scope, 'api', side_effect=[[self.pr], changed]) as lookup:
            with self.assertRaisesRegex(scope.ScopeError, 'head changed'):
                self.invoke()
            self.assertEqual(lookup.call_count, 2)
            self.assertEqual(lookup.call_args.args[0], '/repos/team/studio/pulls/7')
