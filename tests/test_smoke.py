import unittest
import smoke


class ImageTests(unittest.TestCase):
    def parse(self, *steps):
        return smoke.commands({"jobs": {"ci-gate": {"steps": [
            {"name": "Build the image"}, *steps]}}}, "a"*40)

    def test_render_only_checks(self):
        self.assertEqual(self.parse({"run": "probe /healthz ${{ github.sha }}"},
                                    {"if": "failure()", "uses": "upload"},
                                    {"if": "always()", "run": "cleanup"}),
                         ["probe /healthz " + "a"*40])

    def test_no_silent_skips(self):
        for step in [{"run": "true"}, {"uses": "upload"},
                     {"run": "probe /healthz ${{ github.sha }} ${{ secrets.X }}"}]:
            with self.assertRaises(ValueError):
                self.parse(step)
