#!/usr/bin/env python3
"""ghpush - push local files to a GitHub repo in ONE commit and print their GitHub Pages URLs.

macOS-local port of the Cowork skill "sunyi-github-push" (v0.1.0).
Standard library only; runs on the macOS system Python (3.9+).
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import errno
import glob
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSION = "1.0.0"
DEFAULT_API = "https://api.github.com"
QUICK_ACTION_NAME = "Push to GitHub"
MAX_BLOB = 100 * 1024 * 1024      # GitHub hard limit per file
WARN_BLOB = 50 * 1024 * 1024      # GitHub warns above this
CANCEL = "__GHPUSH_CANCEL__"
OTHER = "Other…"

# Exit codes
EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_CANCEL = 0, 1, 2, 3

BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tif", ".tiff", ".heic",
    ".pdf", ".pptx", ".docx", ".xlsx", ".ppt", ".doc", ".xls", ".zip", ".gz", ".tgz",
    ".7z", ".rar", ".mp4", ".mov", ".mp3", ".wav", ".m4a", ".woff", ".woff2", ".ttf",
    ".otf", ".eot", ".exe", ".dmg", ".pkg", ".bin", ".so", ".dylib",
}

SECRET_PATTERNS = [
    ("GitHub token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}"),
    ("AWS access key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("Private key", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY"),
    ("Slack token", r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    ("OpenAI-style key", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}"),
    ("Google API key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("Azure connection string", r"(?i)(?:AccountKey|SharedAccessKey)=[A-Za-z0-9+/=]{20,}"),
    ("Connection string password", r"(?i)\b(?:password|pwd)\s*=\s*[^;\s'\"]{6,}\s*;"),
    ("Hard-coded secret", r"(?i)\b(?:api[_-]?key|secret|token|passwd|password)\b\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"),
]

HELP_DESCRIPTION = """\
Push one or more local files to a GitHub repository in a SINGLE commit, then
print each file's GitHub Pages URL (custom domain first).

  - Text AND binary files (png, pdf, pptx, zip ...) are supported.
  - Asks before overwriting files that already exist in the target folder.
  - Never deletes or renames repo files, never force-pushes.
  - Remembers repos you use in favorite.json (shared with the Cowork skill
    when your OneDrive is synced to this Mac).
"""

HELP_EPILOG = """\
examples:
  ghpush Lab.html                               ask for repo and folder
  ghpush a.html b.html -r musma21/public-download -p public/hol
  ghpush *.html -r musma21/public-download -p / -m "Add labs"   repo root
  ghpush logo.png -p public/img                 folder given; repo menu (Enter = last)
  ghpush report.html -b gh-pages                push to another branch
  ghpush big.html --dry-run                     show the plan, push nothing
  ghpush --list                                 show favorite repos
  python3 ghpush.py --install                   install CLI + Finder Quick Action

repo / folder selection:
  -r missing  -> menu: last repo, then top 5 by use count, or type owner/repo
                 (owner can be omitted: "public-download" -> <your login>/public-download)
  -p missing  -> menu: repo root, or the folder you last used in that repo
  "/" or "." means the repo root.

authentication (token is never stored or printed):
  $GH_TOKEN or $GITHUB_TOKEN, else `gh auth token` (run `gh auth login` once).

environment:
  GHPUSH_FAVORITES   path to favorite.json (default: OneDrive
                     .../Cowork/Quick GitHub/favorite.json, else
                     ~/.config/ghpush/favorite.json)
  GHPUSH_API         API base URL (default https://api.github.com)

exit codes:
  0 ok   1 error   2 usage error   3 cancelled by you
"""


class GhpushError(Exception):
    def __init__(self, msg, code=EXIT_ERR):
        super().__init__(msg)
        self.code = code


class Cancelled(GhpushError):
    def __init__(self, msg="Cancelled. Nothing was pushed."):
        super().__init__(msg, EXIT_CANCEL)


# --------------------------------------------------------------------------- UI
class TtyUI:
    """Prompts on the terminal (stderr), answers from stdin."""

    interactive = True

    def _ask(self, prompt):
        sys.stderr.write(prompt)
        sys.stderr.flush()
        line = sys.stdin.readline()
        if not line:
            raise Cancelled()
        return line.strip()

    def choose(self, prompt, options, default=0):
        sys.stderr.write(prompt + "\n")
        for i, o in enumerate(options, 1):
            sys.stderr.write("  %d) %s\n" % (i, o))
        while True:
            ans = self._ask("Select [1-%d, Enter=%d, q=cancel]: " % (len(options), default + 1))
            if ans == "":
                return options[default]
            if ans.lower() in ("q", "quit", "cancel"):
                raise Cancelled()
            if ans.isdigit() and 1 <= int(ans) <= len(options):
                return options[int(ans) - 1]
            sys.stderr.write("  Invalid choice.\n")

    def text(self, prompt, default=""):
        hint = " [%s]" % default if default else ""
        ans = self._ask("%s%s: " % (prompt, hint))
        return ans or default

    def confirm(self, msg, ok_label="Yes"):
        ans = self._ask("%s\n%s? [y/N]: " % (msg, ok_label))
        return ans.lower() in ("y", "yes")

    def info(self, msg):
        sys.stderr.write(msg + "\n")

    def error(self, msg):
        sys.stderr.write("ghpush: error: %s\n" % msg)

    def result(self, text, copied):
        pass


class BatchUI(TtyUI):
    """No terminal: every missing answer is an error."""

    interactive = False

    def _need(self, what):
        raise GhpushError("%s needed but there is no terminal to ask; pass it as a flag (see ghpush -h)." % what,
                          EXIT_USAGE)

    def choose(self, prompt, options, default=0):
        self._need("A choice (%s)" % prompt.rstrip(":"))

    def text(self, prompt, default=""):
        self._need(prompt)

    def confirm(self, msg, ok_label="Yes"):
        raise GhpushError(msg + "\nRe-run with --yes to confirm.", EXIT_CANCEL)


_OSA_CHOOSE = r'''
on run argv
  set p to item 1 of argv
  set d to item 2 of argv
  set L to items 3 thru -1 of argv
  activate
  set r to choose from list L with title "ghpush" with prompt p default items {d}
  if r is false then return "%s"
  return item 1 of r
end run
''' % CANCEL

_OSA_TEXT = r'''
on run argv
  try
    activate
    set r to display dialog (item 1 of argv) default answer (item 2 of argv) with title "ghpush"
    return text returned of r
  on error number -128
    return "%s"
  end try
end run
''' % CANCEL

_OSA_CONFIRM = r'''
on run argv
  try
    activate
    display dialog (item 1 of argv) buttons {"Cancel", (item 2 of argv)} default button "Cancel" cancel button "Cancel" with title "ghpush" with icon caution
    return "OK"
  on error number -128
    return "%s"
  end try
end run
''' % CANCEL

_OSA_MESSAGE = r'''
on run argv
  activate
  display dialog (item 1 of argv) buttons {"OK"} default button "OK" with title (item 2 of argv)
end run
'''

_OSA_NOTIFY = r'''
on run argv
  display notification (item 1 of argv) with title "ghpush" subtitle (item 2 of argv)
end run
'''


def _osascript(script, *args):
    try:
        p = subprocess.run(["osascript", "-e", script] + [str(a) for a in args],
                           capture_output=True, text=True)
    except FileNotFoundError:
        raise GhpushError("--gui needs macOS (osascript not found).")
    if p.returncode != 0:
        raise GhpushError("Dialog failed: %s" % (p.stderr.strip() or p.returncode))
    return p.stdout.rstrip("\n")


class GuiUI(TtyUI):
    """macOS dialogs via osascript (used by the Finder Quick Action)."""

    interactive = True

    def choose(self, prompt, options, default=0):
        r = _osascript(_OSA_CHOOSE, prompt, options[default], *options)
        if r == CANCEL:
            raise Cancelled()
        return r

    def text(self, prompt, default=""):
        r = _osascript(_OSA_TEXT, prompt, default)
        if r == CANCEL:
            raise Cancelled()
        return r.strip() or default

    def confirm(self, msg, ok_label="Yes"):
        return _osascript(_OSA_CONFIRM, msg, ok_label) != CANCEL

    def info(self, msg):
        sys.stderr.write(msg + "\n")

    def error(self, msg):
        sys.stderr.write("ghpush: error: %s\n" % msg)
        try:
            _osascript(_OSA_MESSAGE, msg, "ghpush — failed")
        except GhpushError:
            pass

    def result(self, text, copied):
        try:
            _osascript(_OSA_NOTIFY, "URLs copied to clipboard" if copied else "Done",
                       text.splitlines()[0])
            _osascript(_OSA_MESSAGE, text + ("\n\n(URLs copied to clipboard)" if copied else ""),
                       "ghpush — pushed")
        except GhpushError:
            pass


# ------------------------------------------------------------------ favorites
def default_favorites_path():
    env = os.environ.get("GHPUSH_FAVORITES")
    if env:
        return os.path.expanduser(env)
    home = os.path.expanduser("~")
    roots = sorted(glob.glob(os.path.join(home, "Library", "CloudStorage", "OneDrive-*")))
    # Prefer the work account (OneDrive-Microsoft / OneDrive-<Company>) over personal
    roots.sort(key=lambda p: (p.endswith("OneDrive-Personal"), p))
    for root in roots:
        for sub in (("Documents", "Cowork"), ("Cowork",)):
            cowork = os.path.join(root, *sub)
            if os.path.isdir(cowork):
                return os.path.join(cowork, "Quick GitHub", "favorite.json")
    return os.path.join(home, ".config", "ghpush", "favorite.json")


def _now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Favorites:
    """favorite.json. Tolerant reader: `repos` may be a list of {repo: ...} or a dict keyed by repo.
    Unknown keys are preserved; the file is written back in the shape it was read."""

    def __init__(self, path):
        self.path = path
        self.data = {"version": 1, "last": None, "repos": []}
        self.exists = False
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = json.load(f)
                self.exists = True
            except (OSError, ValueError) as e:
                raise GhpushError("Cannot read %s: %s" % (path, e))
        self.data.setdefault("repos", [])

    def _entries(self):
        repos = self.data["repos"]
        if isinstance(repos, dict):
            out = []
            for k, v in repos.items():
                v = dict(v or {})
                v.setdefault("repo", k)
                out.append(v)
            return out
        return [dict(r) for r in repos if isinstance(r, dict) and (r.get("repo") or r.get("name"))]

    @staticmethod
    def _name(e):
        return e.get("repo") or e.get("name")

    def last(self):
        return self.data.get("last")

    def ranked(self, n=5):
        return sorted(self._entries(), key=lambda e: (-int(e.get("count") or 0), self._name(e)))[:n]

    def get(self, repo):
        for e in self._entries():
            if (self._name(e) or "").lower() == repo.lower():
                return e
        return None

    def record(self, repo, branch, folder):
        repos = self.data["repos"]
        if isinstance(repos, dict):
            key = next((k for k in repos if k.lower() == repo.lower()), repo)
            e = repos.setdefault(key, {})
        else:
            e = next((r for r in repos if isinstance(r, dict) and
                      (r.get("repo") or r.get("name") or "").lower() == repo.lower()), None)
            if e is None:
                e = {"repo": repo, "count": 0}
                repos.append(e)
        e["count"] = int(e.get("count") or 0) + 1
        e["last_used"] = _now_iso()
        e["branch"] = branch
        e["last_path"] = folder
        self.data["last"] = repo

    def save(self):
        d = os.path.dirname(self.path)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, ".favorite.json.tmp-%d" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, self.path)


# --------------------------------------------------------------------- GitHub
class GitHub:
    def __init__(self, token, api=None):
        self.token = token
        self.api = (api or os.environ.get("GHPUSH_API") or DEFAULT_API).rstrip("/")

    def req(self, method, path, body=None, allow404=False):
        url = path if path.startswith("http") else self.api + path
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(url, data=data, method=method)
        r.add_header("Accept", "application/vnd.github+json")
        r.add_header("X-GitHub-Api-Version", "2022-11-28")
        r.add_header("User-Agent", "ghpush/" + VERSION)
        r.add_header("Authorization", "Bearer " + self.token)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=120) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 404 and allow404:
                return None
            try:
                msg = json.loads(e.read() or b"{}").get("message", "")
            except ValueError:
                msg = ""
            raise GhpushError(("GitHub API %s %s -> HTTP %d %s" % (method, _redact_url(path), e.code, msg)).rstrip())
        except urllib.error.URLError as e:
            raise GhpushError("Cannot reach %s: %s" % (self.api, e.reason))

    @staticmethod
    def q(path):
        return urllib.parse.quote(path, safe="/")


def _redact_url(p):
    return p.split("?")[0]


def find_gh():
    gh = shutil.which("gh")
    if gh:
        return gh
    for c in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh"):
        if os.access(c, os.X_OK):
            return c
    return None


def get_token():
    for k in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(k):
            return os.environ[k].strip()
    gh = find_gh()
    if not gh:
        raise GhpushError("No GitHub token. Install GitHub CLI (brew install gh) and run `gh auth login`, "
                          "or set GH_TOKEN.")
    p = subprocess.run([gh, "auth", "token"], capture_output=True, text=True)
    tok = p.stdout.strip()
    if p.returncode != 0 or not tok:
        raise GhpushError("`gh auth token` returned no token. Run `gh auth login` first.")
    return tok


# ---------------------------------------------------------------------- files
class LocalFile:
    def __init__(self, path):
        self.path = path
        self.name = unicodedata.normalize("NFC", os.path.basename(path))  # macOS stores NFD
        try:
            with open(path, "rb") as f:
                self.data = f.read()
        except OSError as e:
            msg = "Cannot read %s: %s" % (path, e)
            if e.errno in (errno.EDEADLK, errno.EAGAIN):
                msg += ("\nIf this is a OneDrive or other cloud file, in Finder choose "
                        "'Always Keep on This Device', wait for the download to finish, "
                        "then try again. Nothing was pushed.")
            raise GhpushError(msg) from e
        self.size = len(self.data)
        self.text = None
        if os.path.splitext(self.name)[1].lower() not in BINARY_EXT and b"\x00" not in self.data[:8192]:
            try:
                self.text = self.data.decode("utf-8")
            except UnicodeDecodeError:
                pass

    @property
    def is_binary(self):
        return self.text is None


def collect_files(paths):
    files, seen = [], {}
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            raise GhpushError("'%s' is a folder. Pass the files inside it (e.g. folder/*)." % p, EXIT_USAGE)
        if not os.path.isfile(p):
            raise GhpushError("File not found: %s" % p, EXIT_USAGE)
        lf = LocalFile(p)
        if lf.size > MAX_BLOB:
            raise GhpushError("%s is %.1f MB; GitHub rejects files over 100 MB." % (lf.name, lf.size / 1e6))
        if lf.name in seen:
            raise GhpushError("Two files share the name '%s':\n  %s\n  %s" % (lf.name, seen[lf.name], p),
                              EXIT_USAGE)
        seen[lf.name] = p
        files.append(lf)
    return files


def scan_secrets(files):
    hits = []
    for f in files:
        if f.is_binary:
            continue
        for label, pat in SECRET_PATTERNS:
            m = re.search(pat, f.text)
            if m:
                line = f.text.count("\n", 0, m.start()) + 1
                hits.append("%s:%d  %s" % (f.name, line, label))
    return hits


def norm_folder(p):
    p = unicodedata.normalize("NFC", (p or "").strip()).replace("\\", "/").strip("/")
    if p in ("", "."):
        return ""
    parts = [s for s in p.split("/") if s not in ("", ".")]
    if ".." in parts:
        raise GhpushError("Folder may not contain '..': %s" % p, EXIT_USAGE)
    return "/".join(parts)


def show_folder(p):
    return "/" + p if p else "/ (repo root)"


# ----------------------------------------------------------------- resolution
def _split_repo(s, login_cb):
    s = s.strip().strip("/")
    s = re.sub(r"^(?:https?://github\.com/|git@github\.com:)", "", s)
    s = re.sub(r"\.git$", "", s)
    if "/" not in s:
        s = "%s/%s" % (login_cb(), s)
    owner, _, name = s.partition("/")
    name = name.split("/")[0]
    if not owner or not name:
        raise GhpushError("Repo must look like owner/repo: %r" % s, EXIT_USAGE)
    return owner, name


def resolve_repo(arg, fav, ui, login_cb):
    if arg:
        return _split_repo(arg, login_cb)
    names = []
    if fav.last():
        names.append(fav.last())
    for e in fav.ranked(5):
        n = Favorites._name(e)
        if n and n.lower() not in [x.lower() for x in names]:
            names.append(n)
    if not names:
        return _split_repo(ui.text("GitHub repo (owner/repo)"), login_cb)
    labels = []
    for n in names:
        e = fav.get(n) or {}
        tag = []
        if n == fav.last():
            tag.append("last")
        if e.get("count"):
            tag.append("%s×" % e["count"])
        labels.append(n + ("  (%s)" % ", ".join(tag) if tag else ""))
    pick = ui.choose("Which repo?", labels + [OTHER], 0)
    if pick == OTHER:
        return _split_repo(ui.text("GitHub repo (owner/repo)"), login_cb)
    return _split_repo(names[labels.index(pick)], login_cb)


def resolve_folder(arg, fav, repo, ui):
    if arg is not None:
        return norm_folder(arg)
    e = fav.get(repo) or {}
    last = norm_folder(e.get("last_path") or "")
    opts = ["/ (repo root)"]
    if last:
        opts.insert(0, "/" + last + "  (last used)")
    opts.append(OTHER)
    pick = ui.choose("Target folder in %s?" % repo, opts, 0)
    if pick == OTHER:
        return norm_folder(ui.text("Folder in repo (e.g. public/hol, / = root)", last))
    if pick.startswith("/ (repo root)"):
        return ""
    return last


# ---------------------------------------------------------------------- Pages
def pages_urls(gh, owner, name, branch, repo_paths):
    """Return (note, {repo_path: url or reason}) ; note is None when Pages is configured."""
    pages = gh.req("GET", "/repos/%s/%s/pages" % (owner, name), allow404=True)
    if not pages:
        return "This repo has no GitHub Pages configured.", {}
    src = pages.get("source") or {}
    src_branch = src.get("branch")
    src_path = (src.get("path") or "/").strip("/")
    workflow = pages.get("build_type") == "workflow"
    if not workflow and src_branch and src_branch != branch:
        return ("Pages serves branch '%s', not '%s' — no Pages URL for these files." % (src_branch, branch)), {}
    cname = pages.get("cname")
    if not cname and not workflow:
        cpath = (src_path + "/CNAME") if src_path else "CNAME"
        c = gh.req("GET", "/repos/%s/%s/contents/%s?ref=%s" % (owner, name, gh.q(cpath), gh.q(branch)),
                   allow404=True)
        if isinstance(c, dict) and c.get("content"):
            try:
                cname = base64.b64decode(c["content"]).decode("utf-8").strip().splitlines()[0].strip()
            except (ValueError, IndexError):
                cname = None
    if cname:
        base = "https://%s/" % re.sub(r"^https?://", "", cname).strip("/")
    elif pages.get("html_url"):
        base = pages["html_url"].rstrip("/") + "/"
    elif name.lower() == "%s.github.io" % owner.lower():
        base = "https://%s.github.io/" % owner.lower()
    else:
        base = "https://%s.github.io/%s/" % (owner.lower(), name)
    out = {}
    for rp in repo_paths:
        if workflow:
            rel = rp            # Actions-built site: mapping unknown, assume repo root = site root
        elif src_path and not rp.startswith(src_path + "/"):
            out[rp] = "(no Pages URL — outside the Pages source folder /%s)" % src_path
            continue
        else:
            rel = rp[len(src_path) + 1:] if src_path else rp
        out[rp] = base + urllib.parse.quote(rel, safe="/")
    note = "Pages is built by GitHub Actions; URLs assume the repo root is the site root." if workflow else None
    return note, out


# ----------------------------------------------------------------------- push
def default_message(names, folder, conflicts):
    verb = "Update" if conflicts and len(conflicts) == len(names) else ("Add/update" if conflicts else "Add")
    shown = ", ".join(names) if len(names) <= 3 else "%d files" % len(names)
    return "%s %s %s %s" % (verb, shown, "in" if verb == "Update" else "to", folder or "repo root")


def copy_clipboard(text):
    if sys.platform != "darwin" or not shutil.which("pbcopy"):
        return False
    try:
        subprocess.run(["pbcopy"], input=text, text=True, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def run(args, ui):
    fav = Favorites(args.favorites or default_favorites_path())
    files = collect_files(args.files)

    hits = scan_secrets(files)
    if hits and not args.allow_secrets:
        msg = "These files look like they contain credentials:\n  " + "\n  ".join(hits)
        if not ui.confirm(msg, "Push anyway"):
            raise Cancelled()

    gh_holder = {}

    def gh():
        if "gh" not in gh_holder:
            gh_holder["gh"] = GitHub(get_token(), args.api)
        return gh_holder["gh"]

    def login():
        return gh().req("GET", "/user")["login"]

    owner, name = resolve_repo(args.repo, fav, ui, login)
    g = gh()
    info = g.req("GET", "/repos/%s/%s" % (owner, name), allow404=True)
    if not info:
        raise GhpushError("Repo %s/%s not found, or your token cannot see it." % (owner, name))
    owner, name = info["owner"]["login"], info["name"]     # canonical case
    full = "%s/%s" % (owner, name)
    if info.get("archived"):
        raise GhpushError("%s is archived (read-only)." % full)
    if not (info.get("permissions") or {}).get("push", True):
        raise GhpushError("Your account has no push permission on %s." % full)

    folder = resolve_folder(args.path, fav, full, ui)
    default_branch = info.get("default_branch") or "main"
    branch = args.branch or default_branch
    R = "/repos/%s/%s" % (owner, name)

    ref = g.req("GET", "%s/git/ref/heads/%s" % (R, g.q(branch)), allow404=True)
    new_branch = False
    if ref is None:
        if not args.branch:
            raise GhpushError("Default branch '%s' has no commits yet; push an initial commit first." % branch)
        if not ui.confirm("Branch '%s' does not exist in %s." % (branch, full),
                          "Create it from %s" % default_branch):
            raise Cancelled()
        ref = g.req("GET", "%s/git/ref/heads/%s" % (R, g.q(default_branch)))
        new_branch = True
    head = ref["object"]["sha"]
    base_tree = g.req("GET", "%s/git/commits/%s" % (R, head))["tree"]["sha"]

    def listing(at):
        url = "%s/contents/%s?ref=%s" % (R, g.q(folder), at) if folder else "%s/contents?ref=%s" % (R, at)
        res = g.req("GET", url, allow404=True)
        if res is None:
            return {}
        if isinstance(res, dict):
            raise GhpushError("'%s' is a file in %s, not a folder." % (folder, full))
        return {unicodedata.normalize("NFC", x["name"]): x for x in res}

    existing = listing(head)
    conflicts = []
    for f in files:
        x = existing.get(f.name)
        if x is None:
            continue
        if x.get("type") != "file":
            raise GhpushError("'%s' already exists in %s as a %s." % (f.name, show_folder(folder), x.get("type")))
        conflicts.append(f.name)
    if conflicts and not args.yes:
        if not ui.confirm("Already in %s:%s\n  %s" % (full, show_folder(folder), "\n  ".join(conflicts)),
                          "Overwrite %d file%s" % (len(conflicts), "" if len(conflicts) == 1 else "s")):
            raise Cancelled()

    names = [f.name for f in files]
    msg = args.message or default_message(names, folder, conflicts)
    rp = {f.name: (folder + "/" + f.name if folder else f.name) for f in files}
    big = [f.name for f in files if f.size > WARN_BLOB]
    if big:
        ui.info("Warning: over 50 MB (GitHub recommends Git LFS): " + ", ".join(big))

    if args.dry_run:
        lines = ["Dry run — nothing pushed.", "repo:    %s  (branch %s%s)" % (full, branch, ", new" if new_branch else ""),
                 "folder:  %s" % show_folder(folder), "message: %s" % msg]
        for f in files:
            lines.append("  %s %s  %d bytes%s" % ("~" if f.name in conflicts else "+", rp[f.name], f.size,
                                                   "  binary" if f.is_binary else ""))
        print("\n".join(lines))
        return EXIT_OK

    ui.info("Pushing %d file%s to %s:%s ..." % (len(files), "" if len(files) == 1 else "s", full, show_folder(folder)))
    tree = []
    for f in files:
        blob = g.req("POST", "%s/git/blobs" % R,
                     {"content": base64.b64encode(f.data).decode("ascii"), "encoding": "base64"})
        tree.append({"path": rp[f.name], "mode": "100644", "type": "blob", "sha": blob["sha"]})
    new_tree = g.req("POST", "%s/git/trees" % R, {"base_tree": base_tree, "tree": tree})["sha"]
    if new_tree == base_tree:
        print("No changes — the files in %s are already identical. Nothing committed." % full)
        return EXIT_OK
    commit = g.req("POST", "%s/git/commits" % R, {"message": msg, "tree": new_tree, "parents": [head]})
    sha = commit["sha"]
    if new_branch:
        g.req("POST", "%s/git/refs" % R, {"ref": "refs/heads/" + branch, "sha": sha})
    else:
        try:
            g.req("PATCH", "%s/git/refs/heads/%s" % (R, g.q(branch)), {"sha": sha, "force": False})
        except GhpushError as e:
            if "HTTP 422" in str(e):
                raise GhpushError("Branch '%s' moved while pushing (someone else committed). Nothing was "
                                  "changed; run ghpush again." % branch)
            raise

    # verify sizes at the new commit
    after = listing(sha)
    problems = []
    for f in files:
        x = after.get(f.name)
        if x is None:
            problems.append("%s missing after push" % f.name)
        elif int(x.get("size", -1)) != f.size:
            problems.append("%s size %s ≠ local %d" % (f.name, x.get("size"), f.size))

    try:
        fav.record(full, branch, folder)
        fav.save()
    except OSError as e:
        ui.info("Warning: could not update %s: %s" % (fav.path, e))

    note, urls = pages_urls(g, owner, name, branch, [rp[n] for n in names])
    out = ["✅ %s — %s" % (sha[:7], msg)]
    if problems:
        out.append("⚠️ Size check: " + "; ".join(problems))
    if note and not urls:
        out.append(note)
    else:
        for n in names:
            out.append("%s → %s" % (n, urls.get(rp[n], "")))
        if note:
            out.append("(%s)" % note)
    text = "\n".join(out)
    print(text)
    real = [u for u in urls.values() if u.startswith("http")]
    copied = bool(real) and not args.no_copy and copy_clipboard("\n".join(real))
    if copied and not isinstance(ui, GuiUI):
        sys.stderr.write("(URLs copied to clipboard)\n")
    ui.result(text, copied)
    return EXIT_OK


def list_favorites(args):
    fav = Favorites(args.favorites or default_favorites_path())
    print("favorites: %s%s" % (fav.path, "" if fav.exists else "  (not created yet)"))
    for e in fav.ranked(50):
        n = Favorites._name(e)
        print("  %s%-40s %4s×  branch=%s  last_path=/%s  last_used=%s" % (
            "*" if n == fav.last() else " ", n, e.get("count", 0), e.get("branch", "-"),
            e.get("last_path") or "", e.get("last_used") or "-"))
    return EXIT_OK


# -------------------------------------------------------------------- install
def _quick_action_plists(cmd_path):
    command = (
        '# Generated by ghpush --install\n'
        'export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"\n'
        'mkdir -p "$HOME/Library/Logs"\n'
        '"%s" --gui "$@" >>"$HOME/Library/Logs/ghpush.log" 2>&1\n' % cmd_path
    )
    info = {
        "NSServices": [{
            "NSBackgroundColorName": "background",
            "NSIconName": "NSActionTemplate",
            "NSMenuItem": {"default": QUICK_ACTION_NAME},
            "NSMessage": "runWorkflowAsService",
            "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.finder"},
            "NSSendFileTypes": ["public.item"],
        }]
    }
    action = {
        "AMAccepts": {"Container": "List", "Optional": True, "Types": ["com.apple.cocoa.string"]},
        "AMActionVersion": "2.0.3",
        "AMApplication": ["Automator"],
        "AMParameterProperties": {"COMMAND_STRING": {}, "CheckedForUserDefaultShell": {},
                                  "inputMethod": {}, "shell": {}, "source": {}},
        "AMProvides": {"Container": "List", "Types": ["com.apple.cocoa.string"]},
        "ActionBundlePath": "/System/Library/Automator/Run Shell Script.action",
        "ActionName": "Run Shell Script",
        "ActionParameters": {"COMMAND_STRING": command, "CheckedForUserDefaultShell": True,
                             "inputMethod": 1, "shell": "/bin/zsh", "source": ""},
        "BundleIdentifier": "com.apple.RunShellScript",
        "CFBundleVersion": "2.0.3",
        "CanShowSelectedItemsWhenRun": False,
        "CanShowWhenRun": True,
        "Category": ["AMCategoryUtilities"],
        "Class Name": "RunShellScriptAction",
        "InputUUID": str(uuid.uuid4()).upper(),
        "Keywords": ["Shell", "Script", "Command", "Run", "Unix"],
        "OutputUUID": str(uuid.uuid4()).upper(),
        "UUID": str(uuid.uuid4()).upper(),
        "UnlocalizedApplications": ["Automator"],
        "arguments": {},
        "isViewVisible": 1,
        "location": "309.000000:253.000000",
        "nibPath": "/System/Library/Automator/Run Shell Script.action/Contents/Resources/Base.lproj/main.nib",
    }
    doc = {
        "AMApplicationBuild": "523",
        "AMApplicationVersion": "2.10",
        "AMDocumentVersion": "2",
        "actions": [{"action": action, "isViewVisible": 1}],
        "connectors": {},
        "workflowMetaData": {
            "applicationBundleIDsByPath": {},
            "applicationPaths": [],
            "inputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "outputTypeIdentifier": "com.apple.Automator.nothing",
            "presentationMode": 15,
            "processesInput": False,
            "serviceApplicationBundleID": "com.apple.finder",
            "serviceApplicationPath": "/System/Library/CoreServices/Finder.app",
            "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": False,
            "systemImageName": "NSActionTemplate",
            "useAutomaticInputType": False,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }
    return info, doc


def write_quick_action(services_dir, cmd_path):
    wf = os.path.join(services_dir, QUICK_ACTION_NAME + ".workflow")
    contents = os.path.join(wf, "Contents")
    if os.path.isdir(wf):
        shutil.rmtree(wf)
    os.makedirs(contents)
    info, doc = _quick_action_plists(cmd_path)
    with open(os.path.join(contents, "Info.plist"), "wb") as f:
        plistlib.dump(info, f)
    with open(os.path.join(contents, "document.wflow"), "wb") as f:
        plistlib.dump(doc, f)
    return wf


def install(args):
    home = os.path.expanduser("~")
    bindir = os.path.join(home, ".local", "bin")
    target = os.path.join(bindir, "ghpush")
    os.makedirs(bindir, exist_ok=True)
    src = os.path.realpath(__file__)
    if src != os.path.realpath(target):
        shutil.copyfile(src, target)
    os.chmod(target, os.stat(target).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print("✓ CLI          %s" % target)

    wf = write_quick_action(os.path.join(home, "Library", "Services"), target)
    print("✓ Quick Action %s" % wf)
    pbs = "/System/Library/CoreServices/pbs"
    if os.access(pbs, os.X_OK):
        subprocess.run([pbs, "-flush"], capture_output=True)

    print("✓ Favorites    %s" % default_favorites_path())
    gh = find_gh()
    if not gh:
        print("! GitHub CLI not found: brew install gh && gh auth login")
    elif subprocess.run([gh, "auth", "status"], capture_output=True).returncode != 0:
        print("! GitHub CLI not signed in: gh auth login")
    else:
        print("✓ GitHub CLI   signed in")
    if bindir not in os.environ.get("PATH", "").split(os.pathsep):
        print("! %s is not on PATH. Add this line to ~/.zshrc, then open a new terminal:\n"
              "    export PATH=\"$HOME/.local/bin:$PATH\"" % bindir)
    print("\nFinder: select files → right-click → Quick Actions → %s" % QUICK_ACTION_NAME)
    return EXIT_OK


def uninstall(args):
    home = os.path.expanduser("~")
    for p in (os.path.join(home, "Library", "Services", QUICK_ACTION_NAME + ".workflow"),
              os.path.join(home, ".local", "bin", "ghpush")):
        if os.path.isdir(p):
            shutil.rmtree(p)
            print("removed %s" % p)
        elif os.path.exists(p):
            os.remove(p)
            print("removed %s" % p)
    print("favorite.json was kept.")
    return EXIT_OK


# ----------------------------------------------------------------------- main
def build_parser():
    p = argparse.ArgumentParser(prog="ghpush", description=HELP_DESCRIPTION, epilog=HELP_EPILOG,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="*", metavar="FILE", help="local file(s) to push")
    p.add_argument("-r", "--repo", metavar="OWNER/REPO", help="target repository (asked if omitted)")
    p.add_argument("-p", "--path", metavar="FOLDER", help="folder in the repo; '/' = repo root (asked if omitted)")
    p.add_argument("-b", "--branch", metavar="BRANCH",
                   help="branch (default: repo default branch; a new name is created after confirmation)")
    p.add_argument("-m", "--message", metavar="MSG", help="commit message (default: 'Add <files> to <folder>')")
    p.add_argument("-y", "--yes", action="store_true", help="overwrite existing same-name files without asking")
    p.add_argument("-n", "--dry-run", action="store_true", help="show what would be pushed; change nothing")
    p.add_argument("--allow-secrets", action="store_true", help="skip the credential-pattern check")
    p.add_argument("--no-copy", action="store_true", help="do not copy the Pages URLs to the clipboard")
    p.add_argument("--gui", action="store_true", help="use macOS dialogs instead of the terminal (Quick Action)")
    p.add_argument("--favorites", metavar="FILE", help="favorite.json to use (overrides $GHPUSH_FAVORITES)")
    p.add_argument("--api", metavar="URL", help=argparse.SUPPRESS)
    p.add_argument("-l", "--list", action="store_true", help="list favorite repos and exit")
    p.add_argument("--install", action="store_true",
                   help="install to ~/.local/bin/ghpush and add the Finder Quick Action '%s'" % QUICK_ACTION_NAME)
    p.add_argument("--uninstall", action="store_true", help="remove the CLI and the Quick Action")
    p.add_argument("-V", "--version", action="version", version="ghpush " + VERSION)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.install:
        return install(args)
    if args.uninstall:
        return uninstall(args)
    if args.list:
        return list_favorites(args)
    if not args.files:
        parser.print_help()
        return EXIT_USAGE
    ui = GuiUI() if args.gui else (TtyUI() if sys.stdin.isatty() else BatchUI())
    try:
        return run(args, ui)
    except GhpushError as e:
        if e.code == EXIT_CANCEL and isinstance(e, Cancelled):
            ui.info(str(e))
        else:
            ui.error(str(e))
        return e.code
    except KeyboardInterrupt:
        ui.info("\nCancelled. Nothing was pushed.")
        return EXIT_CANCEL


if __name__ == "__main__":
    sys.exit(main())
