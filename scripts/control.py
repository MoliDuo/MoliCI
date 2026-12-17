"""Trusted control plane. Never load or run files from the application."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

ENV = os.environ
REPO = ENV.get("SOURCE_REPO", "")
SOURCE = "source"
INSTALL_BRANCH = "ci/install-molici-notify"
RELEASE_BRANCH = "ci/install-signed-release"
RELEASE_FILE = ".github/workflows/release.yml"
APPROVED = {
    "MoliDuo/MoliMac": "0f53214f8ca9479e7f98189d78f6835da1aed2b36d53375a753759fd0d130fa7",
    "MoliDuo/MoliSwitch": "8cf5ff92dde33af618fe84d3272ff7044063281f6cd513422fac736e8548a24d",
    "MoliDuo/CashierHelper": "fc9c9a65111053fd03bc6fd08f9a0daed275cc288f0c0d658027e86c2bb2c815"
}
NOTIFY = ".github/workflows/notify.yml"
GATE = "MoliCI / ci-gate"
VERIFY_ONLY = REPO in {"MoliDuo/" + name for name in ("MoliMac", "MoliSwitch", "MoliSpec", "CashierHelper")}
IMAGE = "MoliCI / main" if VERIFY_ONLY else "MoliCI / image"
HOLD = re.compile(r"^\s*(?:\[WIP\]|WIP\b|draft\b)", re.I)


def api(path, method="GET", **payload):
    if not re.fullmatch(r"MoliDuo/[A-Za-z][A-Za-z0-9-]*", REPO) or REPO.lower() == "moliduo/molici":
        raise ValueError("Missing repository")
    url = f"https://api.github.com/repos/{REPO}"
    request = Request(url + ("/" + path if path else ""),
                      data=json.dumps(payload).encode() if payload else None,
                      headers={"Authorization": "Bearer " + ENV["GH_TOKEN"],
                               "Content-Type": "application/json"}, method=method)
    with urlopen(request, timeout=40) as response:
        return json.load(response)


def pages(path):
    for page in range(1, 101):
        rows = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        yield from rows
        if len(rows) < 100:
            return
    raise RuntimeError("Pagination limit reached")


def output(**values):
    with open(ENV["GITHUB_OUTPUT"], "a") as stream:
        for key, value in values.items():
            print(f"{key}={value}", file=stream)


def latest(sha, context):
    return next((s for s in pages(f"commits/{sha}/statuses") if s["context"] == context), None)


def report(sha, context, state, description):
    url = f"https://github.com/{ENV['GITHUB_REPOSITORY']}/actions/runs/{ENV['GITHUB_RUN_ID']}"
    api(f"statuses/{sha}", "POST", context=context, state=state,
        description=description, target_url=url)


def eligible_branch(name):
    return (name != "main" and hashlib.sha256(name.encode()).hexdigest() not in json.loads(ENV["IGNORED"])
            and not name.lower().startswith(("dependabot/", "renovate/", "gh-readonly-queue/")))


def eligible(pr):
    head = pr["head"]
    return (pr["state"] == "open" and not pr["draft"] and not HOLD.match(pr["title"])
            and pr["base"]["ref"] == "main" and pr["base"]["repo"]["full_name"] == REPO
            and (head["repo"] or {}).get("full_name") == REPO and eligible_branch(head["ref"])
            and (pr["user"]["type"] == "User" or pr["user"]["login"] == ENV["APP_SLUG"] + "[bot]"))


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def ticket(pr):
    return fingerprint(pr["number"], pr["head"]["ref"], pr["head"]["sha"], pr["base"]["sha"],
                       pr["title"], pr["body"])


def current():
    for pr in pages("pulls?state=open&base=main"):
        if eligible(pr) and ticket(pr) == ENV["TICKET"]:
            return pr
    raise RuntimeError("PR changed or on hold")


def open_branch(branch):
    name, sha = branch["name"], branch["commit"]["sha"]
    slug = quote(REPO.split("/")[0] + ":" + name, safe="")
    previous = api(f"pulls?state=all&head={slug}&sort=created&direction=desc")
    # Respect an existing PR, a deliberate close, and already merged work.
    if previous and (not previous[0]["merged_at"] or previous[0]["head"]["sha"] == sha):
        return None
    commit = api(f"commits/{sha}")
    for account in (commit["author"], commit["committer"]):
        if account and account["type"] == "Bot":
            if name != INSTALL_BRANCH or account["login"] != ENV["APP_SLUG"] + "[bot]":
                return None
    title, _, body = commit["commit"]["message"].partition("\n")
    if not title.strip() or HOLD.match(title):
        return None
    if api(f"compare/main...{sha}")["ahead_by"] == 0:
        return None
    return api("pulls", "POST", head=name, base="main", title=title[:200], body=body.strip())


def plan():
    repo = api("")
    if not repo["private"] or repo["default_branch"] != "main" or repo["full_name"] != REPO:
        raise RuntimeError("Source must be private")
    base = api("git/ref/heads/main")["object"]["sha"]
    retry = ENV.get("RETRY") == "true"
    if ENV.get("RELEASE") == "true":
        report(base, IMAGE, "pending", "Verifying main")
        output(mode="release", ticket=fingerprint(base))
        return
    prs = list(pages("pulls?state=open"))
    known = {p["head"]["ref"] for p in prs if (p["head"]["repo"] or {}).get("full_name") == REPO}
    for branch in pages("branches"):
        if eligible_branch(branch["name"]) and branch["name"] not in known:
            pr = open_branch(branch)
            if pr:
                prs.append(pr)
    for pr in sorted(prs, key=lambda p: p["number"]):
        if not eligible(pr) or pr["base"]["sha"] != base:
            continue
        head = pr["head"]["sha"]
        previous = latest(head, GATE)
        key = ticket(pr)
        if not retry and previous and key in (previous["description"] or "") and previous["state"] != "pending":
            continue
        report(head, GATE, "pending", "Checking " + key)
        if pr["head"]["ref"] in (INSTALL_BRANCH, RELEASE_BRANCH):
            output(install="true")
        output(mode="check", ticket=key)
        return


def git(*args, env=None):
    return subprocess.check_output(["git", "-C", SOURCE, *args], env=env, text=True).strip()


def notification():
    template = (Path(__file__).resolve().parents[1] / "templates/notify.yml").read_bytes()
    if REPO == "MoliDuo/MoliDiary":
        lines = template.splitlines(keepends=True)
        template = b"".join(line.replace(b": [", b":\n      [").replace(b'"', b"'")
                            if b"branches-ignore:" in line else line for line in lines)
    return template


def verify_workflows(pr, sha):
    base = pr["base"]["sha"]
    changes = git("diff", "--no-renames", "--name-only", base, sha, "--", ".github/workflows")
    branch = pr["head"]["ref"]
    if branch not in (INSTALL_BRANCH, RELEASE_BRANCH):
        if changes:
            raise RuntimeError("Workflow changes require manual review")
        return
    expected = [NOTIFY] if branch == INSTALL_BRANCH else []
    if branch == RELEASE_BRANCH or RELEASE_FILE in changes.splitlines():
        if REPO not in APPROVED:
            raise RuntimeError("Release workflow not approved")
        expected.append(RELEASE_FILE)
    diff = git("diff", "--no-renames", "--name-status", base, sha)
    install = ["A\t" + path for path in expected]
    update = branch == RELEASE_BRANCH and diff == "M\t" + RELEASE_FILE
    if diff.splitlines() != install and not update:
        raise RuntimeError("Unexpected installation diff")
    for path in expected:
        if not git("ls-tree", sha, "--", path).startswith("100644 blob "):
            raise RuntimeError("Expected a regular file")
        blob = subprocess.check_output(["git", "-C", SOURCE, "show", sha + ":" + path])
        if path == NOTIFY and blob != notification():
            raise RuntimeError("Unexpected notification workflow")
        if path == RELEASE_FILE and hashlib.sha256(blob).hexdigest() != APPROVED[REPO]:
            raise RuntimeError("Unreviewed release workflow")


def fetch_merge(pr, fetch):
    # GitHub may still advertise the previous merge ref after a push. Request
    # recomputation via the individual PR endpoint, then verify both parents.
    for attempt in range(6):
        fresh = api(f"pulls/{pr['number']}")
        if not eligible(fresh) or ticket(fresh) != ticket(pr) or fresh["mergeable"] is False:
            raise RuntimeError("PR changed or has conflicts")
        if fresh["mergeable"] is True:
            sha = fetch()
            parents = git("show", "-s", "--format=%P", sha).split()
            if parents == [pr["base"]["sha"], pr["head"]["sha"]]:
                return sha
        if attempt < 5:
            time.sleep(3)
    raise RuntimeError("Stale test merge")


def prepare():
    pr = current() if ENV["MODE"] == "check" else None
    ref = f"refs/pull/{pr['number']}/merge" if pr else "refs/heads/main"
    os.mkdir(SOURCE)
    git("init", "-q")
    auth = base64.b64encode(("x-access-token:" + ENV["GH_TOKEN"]).encode()).decode()
    def fetch():
        git("fetch", "--no-tags", f"https://github.com/{REPO}.git", ref, env=dict(
            ENV, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
            GIT_CONFIG_VALUE_0="Authorization: Basic " + auth))
        return git("rev-parse", "FETCH_HEAD")

    sha = fetch_merge(pr, fetch) if pr else fetch()
    if pr:
        verify_workflows(pr, sha)
        with open("pr.json", "w") as stream:
            json.dump(pr, stream)
    elif fingerprint(sha) != ENV["TICKET"]:
        raise RuntimeError("main moved")
    git("checkout", "--detach", "-q", sha)
    output(tree=fingerprint(git("rev-parse", "HEAD^{tree}")))


def reviewed(pr):
    decisions = {}
    for review in pages(f"pulls/{pr['number']}/reviews"):
        if review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            decisions[review["user"]["login"]] = review["state"]
    return "CHANGES_REQUESTED" not in decisions.values()


def merge(pr):
    if not reviewed(pr):
        raise RuntimeError("Changes requested")
    path = f"pulls/{pr['number']}"
    for _ in range(6):
        fresh = api(path)
        if not eligible(fresh) or ticket(fresh) != ENV["TICKET"]:
            raise RuntimeError("PR changed")
        if fresh["mergeable"] is not None:
            break
        time.sleep(2)
    if not fresh["mergeable"] or fresh["mergeable_state"] in ("blocked", "dirty", "behind", "draft"):
        raise RuntimeError("Merge blocked")
    tree = api("git/commits/" + fresh["merge_commit_sha"])["tree"]["sha"]
    if fingerprint(tree) != ENV["TREE"] or api("git/ref/heads/main")["object"]["sha"] != pr["base"]["sha"]:
        raise RuntimeError("Tested tree or base changed")
    result = api(path + "/merge", "PUT", merge_method="squash", sha=pr["head"]["sha"],
                 commit_title=f"{pr['title']} (#{pr['number']})", commit_message=pr["body"] or "")
    if not result["merged"]:
        raise RuntimeError("Merge rejected")
    commit = api("git/commits/" + result["sha"])
    if commit["tree"]["sha"] != tree or [p["sha"] for p in commit["parents"]] != [pr["base"]["sha"]]:
        report(result["sha"], IMAGE, "error", "Merge changed during verification")
        raise RuntimeError("Unexpected merge")
    return result["sha"]


def finish():
    pr = current()
    head = pr["head"]["sha"]
    if ENV["RESULT"] != "success":
        report(head, GATE, "failure", "Failed " + ticket(pr))
        return
    try:
        sha = merge(pr)
    except Exception:
        report(head, GATE, "error", "Merge blocked " + ticket(pr))
        raise
    report(head, GATE, "success", "Passed " + ticket(pr))
    report(sha, IMAGE, "pending", "Verifying merged revision")
    output(ticket=fingerprint(sha))


def record():
    sha = api("git/ref/heads/main")["object"]["sha"]
    if fingerprint(sha) != ENV["TICKET"]:
        raise RuntimeError("main moved")
    if VERIFY_ONLY:
        ok = ENV["RESULT"] == "success"
        report(sha, IMAGE, "success" if ok else "failure", "Verified main" if ok else "Verification failed")
        return
    digest = ENV["DIGEST"]
    if ENV["RESULT"] == "success" and re.fullmatch("sha256:[a-f0-9]{64}", digest):
        report(sha, IMAGE, "success", f"ghcr.io/moliduo/{ENV['IMAGE_NAME']}@{digest}")
    else:
        report(sha, IMAGE, "failure", "Verification or publishing failed")


if __name__ == "__main__":
    try:
        {"plan": plan, "prepare": prepare, "finish": finish, "record": record}[sys.argv[1]]()
    except Exception as error:
        # Never print private API responses, git diagnostics, filenames or commit messages.
        print("Control step failed:", type(error).__name__, getattr(error, "code", ""), file=sys.stdout)
        sys.exit(1)
