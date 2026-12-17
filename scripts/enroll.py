"""Select trusted projects and install the central notification template."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError

import control

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "templates/notify.yml"
WORKFLOW = control.NOTIFY
BRANCH = control.INSTALL_BRANCH
CI = "MoliDuo/MoliCI"


def config(name, branches):
    if not re.fullmatch("[A-Za-z][A-Za-z0-9-]*", name) or name.lower() == "molici":
        raise ValueError("Expected an application repository name")
    image = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name).lower()
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", image):
        raise ValueError("Invalid image name")
    ignore = sorted(hashlib.sha256(b.encode()).hexdigest() for b in branches if b != "main")
    return dict(name=name, image=image, ignore=ignore)


def projects():
    names = json.loads((ROOT / "projects.json").read_text())
    if not isinstance(names, list):
        raise ValueError("Expected a project list")
    result = [config(name, []) for name in names]
    if len({p["image"] for p in result}) != len(names):
        raise ValueError("Duplicate project or package name")
    return result


def matrix(enrolling):
    selected = os.getenv("SELECTED", "")
    result = []
    for project in projects():
        name = project["name"]
        if selected and name != selected:
            continue
        path = ROOT / "baselines" / (name + ".json")
        if not enrolling:
            if not path.exists():
                continue  # No automatic merges until the initial snapshot exists.
            project["ignore"] = json.loads(path.read_text())
        result.append(project)
    if selected and not result:
        raise ValueError("Unknown or uninitialized project")
    control.output(projects=json.dumps(result, separators=(",", ":")))


def optional(path):
    try:
        return control.api(path)
    except HTTPError as error:
        if error.code != 404:
            raise
        return None


def snapshot(name):
    path = "baselines/" + name + ".json"
    if (ROOT / path).exists():
        return
    branches = [branch["name"] for branch in control.pages("branches")]
    if BRANCH in branches:
        raise ValueError("Reserved branch already in use")
    ignored = config(name, branches)["ignore"]
    content = base64.b64encode((json.dumps(ignored, indent=2) + "\n").encode()).decode()
    # Create only. Omitting 'sha' prevents replacing an earlier registration.
    subprocess.run(["gh", "api", "--silent", "--method", "PUT", f"repos/{CI}/contents/{path}",
                    "-f", "branch=main", "-f", "message=ci: record initial exclusions for " + name,
                    "-f", "content=" + content], check=True,
                   env={"GH_TOKEN": os.environ["CENTRAL_TOKEN"], "PATH": os.environ["PATH"], "HOME": os.environ["HOME"]})


def distribute():
    token = os.environ["NOTIFY_TOKEN"].strip()
    if not token.startswith("github_pat_") or any(c.isspace() for c in token):
        raise ValueError("Expected a fine-grained notification token")
    # gh encrypts the value with the recipient repository's public key.
    subprocess.run(["gh", "secret", "set", "MOLICI_NOTIFY", "-R", control.REPO],
                   input=token, text=True, check=True,
                   env={"GH_TOKEN": os.environ["GH_TOKEN"], "PATH": os.environ["PATH"], "HOME": os.environ["HOME"]})


def enroll():
    name = control.REPO.removeprefix("MoliDuo/")
    if name not in [p["name"] for p in projects()]:
        raise ValueError("Not registered")
    repo = control.api("")
    if not (repo["private"] and not repo["archived"] and repo["default_branch"] == "main"
            and repo["allow_squash_merge"] and repo["full_name"] == control.REPO):
        raise ValueError("Expected a private project with main and squash merges")
    template = control.notification()
    current = optional(f"contents/{WORKFLOW}?ref=main")
    if current and base64.b64decode(current["content"]) != template:
        raise ValueError("Existing workflow differs, review manually")
    snapshot(name)
    distribute()
    if current:
        print("Notification secret synchronized")
        return
    branch = optional("git/ref/heads/" + BRANCH)
    if not branch:
        base = control.api("git/ref/heads/main")["object"]["sha"]
        control.api("git/refs", "POST", ref="refs/heads/" + BRANCH, sha=base)
    installed = optional(f"contents/{WORKFLOW}?ref={BRANCH}")
    if installed and base64.b64decode(installed["content"]) != template:
        raise ValueError("Refusing to overwrite pending changes")
    if not installed:
        control.api("contents/" + WORKFLOW, "PUT", branch=BRANCH,
                    message="ci: notify MoliCI on branch pushes",
                    content=base64.b64encode(template).decode())
    # The source push starts the notification job. The controller verifies the
    # exact template before it opens the PR, including on a later retry.
    print("Notification branch prepared")


if __name__ == "__main__":
    try:
        if sys.argv[1] == "install":
            enroll()
        else:
            matrix(sys.argv[1] == "register")
    except Exception as error:
        print("Registration failed:", type(error).__name__, getattr(error, "code", ""))
        sys.exit(1)
