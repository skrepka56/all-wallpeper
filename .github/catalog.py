"""Build the small gallery index from Git tree metadata. Never open imported files."""
import base64
import html
import json
import os
from pathlib import PurePosixPath
import re
import subprocess
from functools import lru_cache
from urllib.parse import quote

INDEX = ".wallpaper/catalog.json"
# Keep the v2.0.0 discovery path synchronized for clients that follow the old URL.
LEGACY_INDEX = ".wallpeper/catalog.json"
FEATURED = ".wallpaper/featured.json"
MAX_RECENT = 24
MAX_BYTES = 40 * 1024 * 1024


def api(endpoint, **data):
    command = ["gh", "api", "repos/" + os.environ["GITHUB_REPOSITORY"] + "/" + endpoint]
    if data:
        command += ["--method", "PATCH" if endpoint.startswith("git/refs/") else "POST", "--input", "-"]
    return json.loads(subprocess.check_output(command, input=json.dumps(data).encode() if data else None))


@lru_cache(maxsize=160)
def tree(sha):
    if not sha:
        return {}
    response = api("git/trees/" + sha)
    if response.get("truncated"):
        raise ValueError("One directory exceeds the Git Trees API limit. Split it into smaller folders.")
    return {f["path"]: f for f in response["tree"]}


def visible(part):
    return bool(part) and part[0] != "." and not any(c in ":\\" or ord(c) < 32 for c in part)


def image(entry):
    return (visible(entry["path"]) and entry["mode"] in ("100644", "100755")
            and entry["path"].lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            and 0 < entry.get("size", 0) <= MAX_BYTES)


def lookup(root, path):
    current = root
    for part in path.split("/"):
        if not visible(part) or part not in current:
            return {}
        node = current[part]
        current = tree(node["sha"]) if node["type"] == "tree" else {}
    return node


def additions(folder, before, after):
    # Unchanged directories cost no requests, even in a deeply nested import.
    previous = tree(before)
    for name, child in tree(after).items():
        old = previous.get(name, {})
        if not visible(name) or old.get("sha") == child["sha"]:
            continue
        path = folder + "/" + name
        if image(child):
            yield path, child["size"]
        elif child["type"] == "tree":
            prior = old.get("sha") if old.get("type") == "tree" else None
            yield from additions(path, prior, child["sha"])


def build(root, old, featured):
    folders = [{"path": n, "sha": e["sha"]} for n, e in root.items()
               if e["type"] == "tree" and visible(n)]
    prior = {f["path"]: f["sha"] for f in old["folders"]}
    picks = {}
    for path, _, title in featured:
        entry = lookup(root, path)
        if entry and image(entry):
            picks[path] = [path, entry["size"], title]
    recent = {}

    def offer(path, size):
        if path not in picks and len(recent) < MAX_RECENT:
            recent[path] = [path, size, PurePosixPath(path).stem.replace("_", " ")]

    for folder in folders:
        name = folder["path"]
        if prior.get(name) == folder["sha"] or len(recent) >= MAX_RECENT:
            continue
        for path, size in additions(name, prior.get(name), folder["sha"]):
            offer(path, size)
            if len(recent) >= MAX_RECENT:
                break
    for path, _, _ in old["chosen"]:
        if len(recent) >= MAX_RECENT:
            break
        if "/" in path and path not in picks:
            item = lookup(root, path)
            if item and image(item):
                offer(path, item["size"])
    for name, item in root.items():
        if image(item):
            picks[name] = [name, item["size"], PurePosixPath(name).stem.replace("_", " ")]
    picks.update(recent)
    return {"folders": folders, "chosen": list(picks.values())}


def render(readme, catalog, sources):
    start, end = "<!-- collections:start -->", "<!-- collections:end -->"
    before, rest = readme.split(start, 1)
    _, after = rest.split(end, 1)
    rows = ["", "<details>", "<summary>Browse all collections</summary>", "",
            "| Collection | Source |", "| --- | --- |"]
    for folder in sorted(catalog["folders"], key=lambda f: f["path"].lower()):
        name = folder["path"]
        label = html.escape(name.replace("--", " / ", 1))
        label = re.sub(r"([\\\[\]|`*_~])", r"\\\1", label)
        source = "Local upload"
        if name in sources:
            source = "[Original ↗](https://github.com/" + quote(sources[name]) + ")"
        rows.append(f"| [{label}](./{quote(name)}/) | {source} |")
    return before + start + "\n".join(rows + ["", "</details>", ""]) + end + after


def main():
    head = api("git/ref/heads/main")["object"]["sha"]
    base = api("git/commits/" + head)["tree"]["sha"]
    root = tree(base)

    def read(path):
        node = root
        for part in path.split("/"):
            entry = node[part]
            if entry["type"] == "tree":
                node = tree(entry["sha"])
        return base64.b64decode(api("git/blobs/" + entry["sha"])["content"]).decode()

    previous = read(INDEX)
    legacy = read(LEGACY_INDEX) if ".wallpeper" in root and "catalog.json" in tree(root[".wallpeper"]["sha"]) else None
    readme = read("README.md")
    result = build(root, json.loads(previous), json.loads(read(FEATURED)))
    encoded = json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n"
    if len(encoded.encode()) > 11 * 1024 * 1024:
        raise ValueError("Move loose images into folders to keep the index small.")
    rendered = render(readme, result, json.loads(read(".wallpaper/sources.json")))
    updates = [{"path": path, "mode": "100644", "type": "blob", "content": value}
               for path, old, value in [(INDEX, previous, encoded), (LEGACY_INDEX, legacy, encoded),
                                        ("README.md", readme, rendered)]
               if old != value]
    print(f'Indexed {len(result["folders"])} folders and {len(result["chosen"])} starter photos.')
    if not updates:
        print("Catalog is current.")
        return
    commit_tree = api("git/trees", base_tree=base, tree=updates)["sha"]
    commit = api("git/commits", tree=commit_tree, parents=[head], message="Refresh wallpaper catalog and collection links")
    # Fast-forward only. A concurrent upload always wins over this run.
    api("git/refs/heads/main", sha=commit["sha"], force=False)


if __name__ == "__main__":
    main()
