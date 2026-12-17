import hashlib
import os
import unittest
from unittest.mock import patch

import control as ci
from changelog import required
from enroll import config


class Pipeline(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, IGNORED='[]', APP_SLUG='example-ci')
        env.start()
        self.addCleanup(env.stop)
        repo = patch.object(ci, "REPO", "MoliDuo/Sample")
        repo.start()
        self.addCleanup(repo.stop)
        self.pr = dict(state="open", draft=False, number=7, title="docs: try pipeline", body="",
                       user=dict(type="Bot", login="example-ci[bot]"), mergeable=True,
                       mergeable_state="clean", merge_commit_sha="merge",
                       base=dict(ref="main", sha="a", repo=dict(full_name=ci.REPO)),
                       head=dict(ref="abc", sha="b", repo=dict(full_name=ci.REPO)))
        os.environ.update(TICKET=ci.ticket(self.pr), TREE=ci.fingerprint("tree"))

    def test_names_and_baseline(self):
        project = config("MoliCashier", ["main", "old"])
        self.assertEqual(project["image"], "moli-cashier")
        self.assertEqual(project["ignore"], [hashlib.sha256(b"old").hexdigest()])
        for name in ("MoliCI", "../repo", "other/repo", "one,two"):
            with self.assertRaises(ValueError):
                config(name, [])
        os.environ["IGNORED"] = '["' + project["ignore"][0] + '"]'
        for branch in ("main", "old", "dependabot/js", "renovate/lock"):
            self.assertFalse(ci.eligible_branch(branch))
        self.assertTrue(ci.eligible_branch("arbitrary-name"))

    def test_hold_and_fork(self):
        self.assertTrue(ci.eligible(self.pr))
        for change in [dict(draft=True), dict(title="WIP: hold"), dict(state="closed"),
                       dict(user=dict(type="Bot", login="other[bot]")),
                       dict(head=dict(self.pr["head"], repo=dict(full_name="fork/Sample")))]:
            self.assertFalse(ci.eligible(dict(self.pr, **change)))

    def test_changelog(self):
        self.assertTrue(required(dict(title="feat: change", body="<!-- 更新日志：无 -->")))
        self.assertFalse(required(dict(title="fix: hidden", body="## 更新日志\n\n无")))
        self.assertFalse(required(dict(title="fix(deps): version", body="")))

    @patch.object(ci, "api")
    def test_merge_checks_head_base_tree(self, api):
        api.side_effect = [[], self.pr, {"tree": {"sha": "tree"}}, {"object": {"sha": "a"}},
                           {"merged": True, "sha": "landed"},
                           {"tree": {"sha": "tree"}, "parents": [{"sha": "a"}]}]
        self.assertEqual(ci.merge(self.pr), "landed")
        call = api.call_args_list[4]
        self.assertEqual(call.args, ("pulls/7/merge", "PUT"))
        self.assertEqual(call.kwargs["sha"], "b")
        self.assertEqual(call.kwargs["merge_method"], "squash")

    @patch.object(ci, "api")
    def test_stale_inputs_never_merge(self, api):
        for responses in [
            [[dict(user=dict(login="reviewer"), state="CHANGES_REQUESTED")]],
            [[], dict(self.pr, draft=True)],
            [[], dict(self.pr, head=dict(self.pr["head"], sha="new"))],
            [[], self.pr, {"tree": {"sha": "other"}}],
            [[], self.pr, {"tree": {"sha": "tree"}}, {"object": {"sha": "new"}}],
        ]:
            api.side_effect = responses
            with self.assertRaises(RuntimeError):
                ci.merge(self.pr)
        self.assertFalse(any("PUT" in call.args for call in api.call_args_list))

    @patch.object(ci, "merge")
    @patch.object(ci, "report")
    @patch.object(ci, "current")
    def test_failed_gate(self, current, report, merge):
        current.return_value = self.pr
        os.environ["RESULT"] = "failure"
        ci.finish()
        merge.assert_not_called()
        self.assertEqual(report.call_args.args[2], "failure")

    @patch.object(ci, "api")
    def test_closed_pr_stays_closed(self, api):
        api.return_value = [{"merged_at": None}]
        self.assertIsNone(ci.open_branch(dict(name="abc", commit=dict(sha="b"))))
        self.assertEqual(api.call_count, 1)
