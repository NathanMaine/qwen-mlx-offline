#!/usr/bin/env python3
"""Fail if anything that identifies this machine, or a secret, is in the given files.

  leak_scan.py PATH...            scan files and folders
  leak_scan.py --diff BASE        also scan the lines added since a git ref

The values to look for are collected from this machine at run time and are never
written or printed: a finding names the file and the category only. Standard
library only.
"""
import argparse
import getpass
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# The repo's own public address is how people clone it. It is removed before the
# scan so it does not count as the owner's username; any other use still does.
PUBLIC_REPO = re.compile(r"(?:https://)?(?:github\.com/)?NathanMaine/qwen-mlx-offline(?:\.git)?")

# The last alternative is not mail at all: retina image names such as logo@2x.png.
SAFE_EMAIL_DOMAINS = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|example|invalid|test|localhost)$"
                                r"|^\dx\.(?:png|jpe?g|gif|svg|webp)$")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
PATTERNS = {
    "home-path": re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[A-Za-z0-9._-]+"),
    "local-path": re.compile(r"/var/" r"folders/|/Volumes/[A-Za-z0-9._-]"),
    # RFC 1918, link-local, the 100.64/10 overlay range (Tailscale) and IPv6 ULA.
    "private-ip": re.compile(r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254"
                             r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\d|\.\d)"
                             r"|\b[Ff][CcDd][0-9A-Fa-f]{2}:(?:[0-9A-Fa-f]{0,4}:)+[0-9A-Fa-f]{0,4}"
                             r"|\b[Ff][Ee]80::[0-9A-Fa-f:]*[0-9A-Fa-f]"),
    "private-key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "secret-token": re.compile(r"\bsk-[A-Za-z0-9_-]{6,}|\bgh[pousr]_[A-Za-z0-9]{20,}"
                               r"|\bgithub_pat_[A-Za-z0-9_]{22,}|\bhf_[A-Za-z0-9]{30,}"
                               r"|\bnvapi-[A-Za-z0-9_-]{20,}|\bxox[abprs]-[A-Za-z0-9-]{10,}"
                               r"|\bAIza[0-9A-Za-z_-]{35}|\b[rs]k_live_[A-Za-z0-9]{16,}"
                               r"|\bAKIA[0-9A-Z]{16}\b|\bBearer\s+[A-Za-z0-9._-]{20,}"
                               r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"
                               # name = value, where the value is written out
                               r"|(?i:(?<![A-Za-z])(?:password|passwd|client_secret|secret_key|api_?key"
                               r"|secret_access_key|access_token|auth_token|api_token))[\"']?\s*[:=]\s*[\"']?(?![$<{*]|os\.|None\b|null\b)"
                               r"[^\s\"',;()\[\]]{8,}"),
}
# Short patterns turn up by chance in compressed image and video data, so only
# long or unmistakable ones are looked for there.
BINARY_PATTERNS = {
    "home-path": re.compile(rb"(?:/Users/|/home/)[A-Za-z0-9._-]{3,}"),
    "local-path": re.compile(rb"/var/" rb"folders/|/Volumes/[A-Za-z0-9._-]{3,}"),
    "private-ip": re.compile(rb"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254"
                             rb"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\d|\.\d)"),
    "private-key": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "secret-token": re.compile(rb"sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,}"
                               rb"|hf_[A-Za-z0-9]{30,}|nvapi-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}"
                               rb"|Bearer\s+[A-Za-z0-9._-]{20,}"
                               rb"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"),
}
# Stricter than EMAIL, so that noise in compressed data does not look like one.
BINARY_EMAIL = re.compile(rb"[A-Za-z0-9._%+-]{3,}@([A-Za-z0-9-]{3,}\.(?:com|net|org|io|ai|dev|edu|gov|co))\b")
# PNG, GIF, JPEG, WebM, zip. Anything else, PDF included, is read as text.
BINARY_MAGIC = (b"\x89PNG", b"GIF8", b"\xff\xd8\xff", b"\x1a\x45\xdf\xa3", b"PK\x03\x04")


class Blocklist:
    def __init__(self, literals):
        self.literals = {category: [v for v in values if v and len(v) >= 3]
                         for category, values in literals.items()}

    @classmethod
    def from_machine(cls, repo=REPO):
        def out(*cmd):
            try:
                return subprocess.run(cmd, capture_output=True, text=True, timeout=10,
                                      cwd=repo).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                return ""

        hosts = {platform.node(), platform.node().split(".")[0],
                 out("scutil", "--get", "ComputerName"), out("scutil", "--get", "LocalHostName")}
        env_values = []
        for env_file in repo.glob(".env*"):
            for line in env_file.read_text(errors="replace").splitlines():
                value = line.partition("=")[2].strip().strip("\"'")
                if len(value) >= 8:
                    env_values.append(value)
        return cls({
            "os-user": [os.environ.get("USER", ""), getpass.getuser()],
            "home-path": [os.path.expanduser("~")],
            "repo-parent-path": [str(repo.parent)],
            "hostname": sorted(hosts),
            "git-name": [out("git", "config", "user.name")],
            "git-email": [out("git", "config", "user.email")],
            "env-value": env_values,
        })

    def find(self, text):
        """Categories found in the text, sorted. Empty means clean."""
        text = PUBLIC_REPO.sub(" ", text)
        low = text.lower()
        found = {c for c, values in self.literals.items() if any(v.lower() in low for v in values)}
        found |= {c for c, pattern in PATTERNS.items() if pattern.search(text)}
        if any(not SAFE_EMAIL_DOMAINS.search(domain.lower()) for domain in EMAIL.findall(text)):
            found.add("email-address")
        return sorted(found)

    def find_bytes(self, data):
        low = data.lower()
        found = {c for c, values in self.literals.items()
                 if any(v.lower().encode() in low for v in values)}
        found |= {c for c, pattern in BINARY_PATTERNS.items() if pattern.search(data)}
        if any(not SAFE_EMAIL_DOMAINS.search(d.decode().lower()) for d in BINARY_EMAIL.findall(data)):
            found.add("email-address")
        return sorted(found)

    def find_file(self, path):
        data = Path(path).read_bytes()
        if data.startswith(BINARY_MAGIC) or data[4:8] == b"ftyp":
            return self.find_bytes(data)
        # One stray byte or NUL must not switch the text checks off.
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return self.find(data.decode("utf-16", "replace"))
        return self.find(data.decode("utf-8", "replace").replace("\x00", ""))


def scan(paths, blocklist):
    """(findings, number of files). Names inside each folder are checked too."""
    findings, scanned = [], 0
    for root in map(Path, paths):
        if root.is_dir():
            files = (f for f in sorted(root.rglob("*")) if f.is_file() and "__pycache__" not in f.parts)
        else:
            files = [root]
        for f in files:
            scanned += 1
            name = str(f.relative_to(root)) if root.is_dir() else f.name
            # Do not print the name itself: it is what leaked.
            findings += [(f"a file name under {root}", c) for c in blocklist.find(name)]
            findings += [(str(f), c) for c in blocklist.find_file(f)]
    return findings, scanned


def added_lines(base):
    diff = subprocess.run(["git", "--no-pager", "diff", "-U0", "--no-color", base], cwd=REPO,
                          capture_output=True, text=True, check=True, timeout=60).stdout
    return "\n".join(line[1:] for line in diff.splitlines()
                     if line.startswith("+") and not line.startswith("+++"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--diff", metavar="BASE")
    args = parser.parse_args()
    blocklist = Blocklist.from_machine()
    findings, scanned = scan(args.paths, blocklist)
    if args.diff:
        findings += [(f"lines added since {args.diff}", c) for c in blocklist.find(added_lines(args.diff))]
    for where, category in findings:
        print(f"LEAK  {category}  {where}")
    checked = sorted({c for c, v in blocklist.literals.items() if v} | set(PATTERNS) | {"email-address"})
    print(f"{'FAILED' if findings else 'clean'}: {scanned} files, categories: {', '.join(checked)}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
