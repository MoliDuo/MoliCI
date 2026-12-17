"""Validate the app changelog and the PR's user-visible change policy."""
import json
import re
import subprocess
from pathlib import Path


def validate(entries):
    if not isinstance(entries, list):
        raise ValueError("Expected an array")
    for item in entries:
        if not (isinstance(item, dict)
                and re.fullmatch(r"\d{4}-\d\d-\d\d", item.get("date", ""))
                and isinstance(item.get("items"), list) and item["items"]
                and all(isinstance(s, str) and s for s in item["items"])
                and all(isinstance(item.get(k, ""), str) for k in ("title", "version"))):
            raise ValueError("Invalid entry")
    dates = [item["date"] for item in entries]
    if dates != sorted(dates, reverse=True):
        raise ValueError("Out of order")


def required(pr):
    title = pr["title"]
    if re.match(r"^[a-z]+\(deps\)!?:", title):
        return False
    body = re.sub(r"<!--.*?-->", "", pr["body"] or "", flags=re.S)
    visible = re.match(r"^(feat|fix|perf)(\([^)]*\))?!?:|^[a-z]+(\([^)]*\))?!:", title)
    exempt = re.search(r"更新日志[:：]\s*无|^#+\s*更新日志\s*\n\s*无[\s。.]*$", body, re.M)
    return bool(visible and not exempt)


if __name__ == "__main__":
    validate(json.loads(Path("changelog.json").read_text()))
    path = Path("../pr.json")
    if path.exists():
        pr = json.loads(path.read_text())
        if required(pr):
            diff = pr["base"]["sha"] + "..." + pr["head"]["sha"]
            if not subprocess.check_output(["git", "diff", "--name-only", diff, "--", "changelog.json"]):
                raise ValueError("Missing changelog")
