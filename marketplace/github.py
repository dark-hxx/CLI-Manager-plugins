"""The few GitHub calls the store makes. Everything goes through `gh`, so no token is handled here."""
import base64
import json
import re
import subprocess

from validation import require


class Missing(Exception):
    """GitHub answered: there is no such thing. Anything else that fails is only unknown."""


class Unavailable(Exception):
    """No usable answer: a network error, a rate limit, or a server error."""


def run(*args, stdin=None):
    done = subprocess.run(["gh", *args], input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode:
        error = done.stderr.decode("utf8", "replace").strip()
        raise (Missing if "HTTP 404" in error else Unavailable)(error[-300:] or "gh failed")
    return done.stdout


def api(path, *options, body=None):
    if body is not None:
        options += ("--input", "-")
        body = json.dumps(body).encode()
    raw = run("api", path, *options, stdin=body)
    return json.loads(raw) if raw.strip() else None


def repository(name):
    require(isinstance(name, str)
            and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}", name)
            and name.split("/")[1] not in (".", "..") and not name.lower().endswith(".git"),
            "expected a GitHub repository in owner/name form")
    return name


def asset(repo, tag, name):
    return run("release", "download", tag, "--repo", repo, "--pattern", name, "--output", "-")


def release_assets(repo, tag):
    """Names of the files on a Release, or None when GitHub says there is no such Release."""
    try:
        return {a["name"] for a in api(f"repos/{repo}/releases/tags/{tag}")["assets"]}
    except Missing:
        return None


def branch_file(repo, branch, path):
    """A file as the branch has it now, or None. Read through the API: no CDN cache is involved."""
    try:
        return run("api", f"repos/{repo}/contents/{path}?ref={branch}",
                   "-H", "Accept: application/vnd.github.raw+json")
    except Missing:
        return None


def commit_files(repo, branch, files, message):
    """Put files on a branch in one commit, creating the branch without history when it is new."""
    try:
        parent = api(f"repos/{repo}/git/ref/heads/{branch}")["object"]["sha"]
        base = api(f"repos/{repo}/git/commits/{parent}")["tree"]["sha"]
    except Missing:
        parent = base = None
    tree = []
    for path, data in files.items():
        blob = api(f"repos/{repo}/git/blobs", body={"content": base64.b64encode(data).decode(),
                                                    "encoding": "base64"})
        tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    made = api(f"repos/{repo}/git/trees", body={"tree": tree, **({"base_tree": base} if base else {})})
    commit = api(f"repos/{repo}/git/commits", body={
        "message": message, "tree": made["sha"], "parents": [parent] if parent else []})
    if parent:
        # Never forced: a branch that moved meanwhile refuses this commit.
        api(f"repos/{repo}/git/refs/heads/{branch}", "-X", "PATCH", body={"sha": commit["sha"], "force": False})
    else:
        api(f"repos/{repo}/git/refs", body={"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
