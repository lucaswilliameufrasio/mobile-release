"""Inspect a committed source snapshot without running the app or its build."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def snapshot(repo, sha, root):
    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args])

    if not re.fullmatch("[a-f0-9]{40}", sha) or git("rev-parse", "HEAD").decode().strip() != sha:
        raise ValueError("Expected the exact checked-out commit")
    for entry in git("ls-tree", "-rz", sha).split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, _, oid = meta.split()
        if mode not in (b"100644", b"100755"):
            raise ValueError("Review symlinks and submodules separately before release")
        path = root / os.fsdecode(name)
        if not path.is_relative_to(root) or ".." in path.parts:
            raise ValueError("Invalid snapshot path")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(git("cat-file", "blob", oid))


def findings(tool, data):
    if tool == "Gitleaks":
        return [(x["RuleID"], x["File"], x["StartLine"]) for x in data]
    if tool == "Semgrep":
        if data["errors"] or not data["paths"]["scanned"]:
            raise ValueError("Incomplete scan")
        return [(x["check_id"], x["path"], x["start"]["line"]) for x in data["results"]]
    if tool == "Zizmor":
        return [(x["ident"], ".github/workflows", "") for x in data]
    return [(v["id"], pkg["package"]["name"], pkg["package"].get("version", ""))
            for result in data["results"] for pkg in result["packages"]
            for v in pkg.get("vulnerabilities", [])]


def scan(root):
    rules = Path(__file__).resolve().with_name("release-rules.yml")
    Path("defaults.toml").write_text("[extend]\nuseDefault = true\n")
    Path("empty.toml").touch()
    Path("empty.ignore").touch()
    commands = {
        "Gitleaks": ["gitleaks", "dir", "--redact", "--ignore-gitleaks-allow",
                     "-i", "empty.ignore", "-c", "defaults.toml", "-f", "json", "-r", "-", root],
        "Zizmor": ["zizmor", "--offline", "--no-config", "--no-ignores", "--min-severity",
                   "high", "--format", "json", root / ".github/workflows"],
        "Semgrep": ["semgrep", "scan", "--config", rules, "--metrics=off", "--disable-version-check",
                    "--no-git-ignore", "--disable-nosem", "--strict", "--json", root],
        "OSV": ["osv-scanner", "scan", "source", "--config=empty.toml", "--recursive",
                "--no-ignore", "--format=json", root],
    }
    failed = False
    for tool, command in commands.items():
        try:
            result = subprocess.run(command, capture_output=True, timeout=300,
                                    env={"PATH": os.environ["PATH"], "HOME": os.getcwd(),
                                         "LANG": "C.UTF-8"})
            hits = findings(tool, json.loads(result.stdout))
            if result.returncode and not hits:
                raise ValueError("Nonzero exit")
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
            print(f"- {tool}: ERROR ({type(error).__name__}); check installation, inputs and network.")
            failed = True
            continue
        print(f"- {tool}: {'BLOCK' if hits else 'PASS'} ({len(hits)})")
        failed |= bool(hits)
        for hit in hits[:20]:
            # Never emit source, secret values, arbitrary Markdown or Actions commands.
            label = re.sub(r"[^a-zA-Z0-9./_ -]", "-", " ".join(map(str, hit)))
            print(f"  - `{label[:180]}`")
    return int(failed)


def main(repo, sha):
    print(f"## Release security: `{sha}`", flush=True)
    with tempfile.TemporaryDirectory() as work:
        root = Path(work) / "source"
        snapshot(repo, sha, root)
        previous = os.getcwd()
        try:
            os.chdir(work)
            return scan(Path("source"))
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
