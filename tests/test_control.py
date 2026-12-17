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

    @patch.object(ci, "output")
    @patch.object(ci, "report")
    @patch.object(ci, "api")
    def test_empty_queue_ignores_existing_work(self, api, report, output):
        os.environ["IGNORED"] = '["' + hashlib.sha256(b"old").hexdigest() + '"]'
        api.side_effect = [dict(private=True, default_branch="main", full_name=ci.REPO),
                           {"object": {"sha": "a"}}, [], [{"name": "old"}, {"name": "main"}]]
        ci.plan()
        report.assert_not_called()
        output.assert_not_called()

    @patch.object(ci, "output")
    @patch.object(ci, "report")
    @patch.object(ci, "api")
    def test_retry_requires_new_input_or_explicit_request(self, api, report, output):
        for retry in ("false", "true"):
            os.environ["RETRY"] = retry
            api.side_effect = [dict(private=True, default_branch="main", full_name=ci.REPO),
                               {"object": {"sha": "a"}}, [self.pr], [{"name": "abc"}],
                               [dict(context=ci.GATE, state="failure", description=ci.ticket(self.pr))]]
            ci.plan()
            if retry == "false":
                report.assert_not_called()
                output.assert_not_called()
        output.assert_called_once_with(mode="check", ticket=ci.ticket(self.pr))
        self.assertEqual(report.call_args.args[2], "pending")

    @patch.object(ci, "api")
    def test_open_pr_from_new_branch(self, api):
        branch = {"name": "topic", "commit": {"sha": "b"}}
        api.side_effect = [[], {"author": None, "committer": None, "commit": {"message": "docs: verify\n\nSummary"}},
                           {"ahead_by": 1}, self.pr]
        self.assertEqual(ci.open_branch(branch), self.pr)
        api.assert_called_with("pulls", "POST", head="topic", base="main",
                               title="docs: verify", body="Summary")

    @patch.object(ci, "report")
    @patch.object(ci, "api")
    def test_record_matches_main_and_requires_digest(self, api, report):
        api.return_value = {"object": {"sha": "a"}}
        os.environ.update(RESULT="success", DIGEST="", IMAGE_NAME="example", TICKET=ci.fingerprint("b"))
        with self.assertRaises(RuntimeError):
            ci.record()
        report.assert_not_called()
        os.environ["TICKET"] = ci.fingerprint("a")
        ci.record()
        self.assertEqual(report.call_args.args[2], "failure")
        os.environ["DIGEST"] = "sha256:" + "8" * 64
        ci.record()
        report.assert_called_with("a", ci.IMAGE, "success", "ghcr.io/moliduo/example@" + os.environ["DIGEST"])

    @patch.object(ci.time, "sleep")
    @patch.object(ci, "git")
    @patch.object(ci, "api")
    def test_refresh_stale_merge_without_accepting_changed_pr(self, api, git, sleep):
        api.side_effect = [dict(self.pr, mergeable=None), self.pr, self.pr]
        git.side_effect = ["a old", "a b"]
        self.assertEqual(ci.fetch_merge(self.pr, iter(["stale", "fresh"]).__next__), "fresh")
        self.assertEqual(sleep.call_count, 2)
        api.side_effect = [dict(self.pr, head=dict(self.pr["head"], sha="changed"))]
        with self.assertRaises(RuntimeError):
            ci.fetch_merge(self.pr, self.fail)

    @patch.object(ci.time, "sleep")
    @patch.object(ci, "git", return_value="wrong b")
    @patch.object(ci, "api")
    def test_expired_merge_ref_fails_closed(self, api, git, sleep):
        api.return_value = self.pr
        with self.assertRaises(RuntimeError):
            ci.fetch_merge(self.pr, lambda: "stale")
