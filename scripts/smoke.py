"""Run the migrated projects' private image tests, without a Gitea runner."""
import os
from pathlib import Path
import subprocess
import yaml


def commands(workflow, sha):
    steps = workflow["jobs"]["ci-gate"]["steps"]
    build, = [i for i, step in enumerate(steps) if step.get("name") == "Build the image"]
    tests = []
    for step in steps[build + 1:]:
        if step.get("if") in ("failure()", "always()"):
            continue  # Disposable runner. Never upload diagnostics to the public project.
        if step.keys() - {"name", "run"}:
            raise ValueError("Unsupported smoke step")
        script = step["run"].replace("${{ github.sha }}", sha)
        if "${{" in script:
            raise ValueError("Unsupported expression")
        tests.append(script)
    if not tests or not any("/healthz" in s and sha in s for s in tests):
        raise ValueError("Missing revision probe")
    return tests


if __name__ == "__main__":
    source = Path(".gitea/workflows/ci.yml")
    for test in commands(yaml.safe_load(source.read_text()), os.environ["APP_VERSION"]):
        subprocess.run(["bash", "-eo", "pipefail", "-c", test], check=True)
