import base64
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import control
import enroll


class Registration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "projects.json").write_text('["Sample"]')
        for change in (patch.object(enroll, "ROOT", self.root),
                       patch.object(control, "REPO", "MoliDuo/Sample"),
                       patch.dict(os.environ, SELECTED="", GH_TOKEN="test-token",
                                  CENTRAL_TOKEN="test-token", NOTIFY_TOKEN="github_pat_example")):
            change.start()
            self.addCleanup(change.stop)
        self.repo = dict(private=True, archived=False, allow_squash_merge=True,
                         default_branch="main", full_name=control.REPO)

    @patch.object(control, "output")
    def test_unknown_target_and_missing_baseline_are_not_runnable(self, output):
        enroll.matrix(True)
        self.assertEqual(json.loads(output.call_args.kwargs["projects"])[0]["name"], "Sample")
        enroll.matrix(False)
        output.assert_called_with(projects="[]")
        os.environ["SELECTED"] = "Unknown"
        with self.assertRaises(ValueError):
            enroll.matrix(False)

    @patch.object(control, "api")
    @patch.object(enroll, "distribute")
    def test_existing_workflow_is_never_overwritten(self, distribute, api):
        api.side_effect = [self.repo, dict(content=base64.b64encode(b"other"))]
        with self.assertRaises(ValueError):
            enroll.enroll()
        distribute.assert_not_called()

    @patch.object(control, "api")
    @patch.object(enroll, "distribute")
    def test_reenroll_only_syncs_secret(self, distribute, api):
        (self.root / "baselines").mkdir()
        (self.root / "baselines/Sample.json").write_text("[]")
        api.side_effect = [self.repo, dict(content=base64.b64encode(enroll.TEMPLATE.read_bytes()))]
        with patch("sys.stdout", new=io.StringIO()):
            enroll.enroll()
        distribute.assert_called_once_with()
        self.assertEqual(api.call_count, 2)

    @patch.object(enroll.subprocess, "run")
    def test_secret_only_on_stdin(self, run):
        enroll.distribute()
        call = run.call_args
        self.assertNotIn("github_pat_example", str(call.args))
        self.assertEqual(call.kwargs["input"], "github_pat_example")
        self.assertNotIn("NOTIFY_TOKEN", call.kwargs["env"])
        self.assertNotIn("CENTRAL_TOKEN", call.kwargs["env"])

    @patch.object(control, "api")
    @patch.object(enroll, "snapshot")
    @patch.object(enroll, "distribute")
    @patch.object(enroll, "optional", return_value=None)
    def test_installs_only_on_topic_branch(self, optional, distribute, snapshot, api):
        api.side_effect = [self.repo, {"object": {"sha": "base"}}, {}, {}]
        with patch("sys.stdout", new=io.StringIO()):
            enroll.enroll()
        snapshot.assert_called_once_with("Sample")
        distribute.assert_called_once_with()
        call = api.call_args_list[-1]
        self.assertEqual(call.args, ("contents/" + control.NOTIFY, "PUT"))
        self.assertEqual(call.kwargs["branch"], control.INSTALL_BRANCH)
        self.assertEqual(base64.b64decode(call.kwargs["content"]), enroll.TEMPLATE.read_bytes())

    def test_exact_template_only(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, stdout=subprocess.DEVNULL)

        git("init", "-q")
        git("config", "user.name", "Test")
        git("config", "user.email", "ci@example.com")
        git("commit", "--allow-empty", "-m", "baseline")
        target = self.root / control.NOTIFY
        target.parent.mkdir(parents=True)
        target.write_bytes(enroll.TEMPLATE.read_bytes())
        git("add", control.NOTIFY)
        git("commit", "-m", "install")
        pr = {"base": {"sha": "HEAD^"}, "head": {"ref": control.INSTALL_BRANCH}}
        with patch.object(control, "SOURCE", str(self.root)):
            control.verify_workflows(pr, "HEAD")
            with self.assertRaises(RuntimeError):
                control.verify_workflows(dict(pr, head={"ref": "other"}), "HEAD")
            git("add", "projects.json")
            git("commit", "--amend", "--no-edit")
            with self.assertRaises(RuntimeError):
                control.verify_workflows(pr, "HEAD")
            git("rm", "--cached", "projects.json")
            target.write_bytes(b"modified")
            git("commit", "--amend", "--no-edit", "-a")
            with self.assertRaises(RuntimeError):
                control.verify_workflows(pr, "HEAD")

    def test_release_workflow_requires_exact_preapproved_bytes_and_repo(self):
        import hashlib
        pr = {"base": {"sha": "a"}, "head": {"ref": control.RELEASE_BRANCH}}
        with patch.object(control, "git", side_effect=["file", "A\t" + control.RELEASE_FILE,
                                                      "100644 blob hash"]*2), \
                patch.object(control.subprocess, "check_output", return_value=b"safe"), \
                patch.dict(control.APPROVED, {control.REPO: hashlib.sha256(b"safe").hexdigest()}):
            control.verify_workflows(pr, "b")
            control.APPROVED[control.REPO] = "bad"
            with self.assertRaises(RuntimeError):
                control.verify_workflows(pr, "b")
