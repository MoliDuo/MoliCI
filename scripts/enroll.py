"""Enroll a private MoliDuo project. Only the central Actions variable changes."""
import hashlib
import json
import re
import subprocess
import sys

CI = "MoliDuo/MoliCI"


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)


def config(name, branches):
    if not re.fullmatch("[A-Za-z][A-Za-z0-9-]*", name) or name.lower() == "molici":
        raise ValueError("Expected an application repository name")
    image = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name).lower()
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", image):
        raise ValueError("Invalid image name")
    ignore = sorted(hashlib.sha256(b.encode()).hexdigest() for b in branches if b != "main")
    return dict(name=name, image=image, ignore=ignore)


def enroll(name):
    config(name, [])
    path = "repos/MoliDuo/" + name
    repo = json.loads(gh("api", path))
    if not (repo["private"] and not repo["archived"] and repo["default_branch"] == "main"
            and repo["allow_squash_merge"] and repo["full_name"] == "MoliDuo/" + name):
        raise ValueError("Require a private active project with main and squash merges")
    variables = json.loads(gh("api", "--paginate", "--slurp", f"repos/{CI}/actions/variables"))
    values = {v["name"]: v["value"] for page in variables for v in page["variables"]}
    projects = json.loads(values.get("PROJECTS", "[]"))
    if any(p["name"] == name for p in projects):
        print("Already enrolled")
        return
    branches = gh("api", "--paginate", path + "/branches", "--jq", ".[].name").splitlines()
    project = config(name, branches)
    if any(p["image"] == project["image"] for p in projects):
        raise ValueError("Duplicate image name")
    projects.append(project)
    gh("variable", "set", "PROJECTS", "-R", CI, "--body", json.dumps(projects, separators=(",", ":")))
    print(f"Enrolled {name}, excluding {len(project['ignore'])} pre-existing branches")


if __name__ == "__main__":
    enroll(sys.argv[1])
