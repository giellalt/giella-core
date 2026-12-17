#!/usr/bin/env python3
"""Download the analysis of the corpus repo you are standing in.

The corpora are analysed in the cloud (cloudanalysis). Run this script in
the root of a corpus repo, and it downloads the analysis of that repo into
analysed/:

    cd corpus-sme
    cloudanalysis-download.py                    the newest analysis
    cloudanalysis-download.py --list             all analyses that can be downloaded
    cloudanalysis-download.py --bundle 13ae84e6  an older one (an id from --list)

The analysed files are .jsonl files, `analysed/…/x.html.jsonl` for
`converted/…/x.html.xml`. After the download they are converted to the old
.xml format (which `ccat --dep` reads) by corpus-analysed-jsonl-to-xml.py,
which is next to this script; --no-convert skips that.

`analysed/manifest.json` says what was analysed: which commit of the repo,
with which analyser, and which files failed.

Nothing is done if analysed/ already exists.

Open corpora (corpus-xxx) are downloaded without logging in anywhere.

Closed corpora (corpus-xxx-x-closed): whoever may read the repo on GitHub
may download its analysis. The first time, the script asks you to log in
with GitHub, in a browser (it shows a link and a code); after that it
remembers the login (in ~/.config/giella/cloudanalysis-download.json) and
renews it by itself. The login can do one thing only: tell which repos you
can read on GitHub. --logout forgets it. How and why, in detail:
https://github.com/giellalt/cloudanalysis/tree/main/design_docs

In CI, set CLOUDANALYSIS_GITHUB_TOKEN to a token that can read the repo
instead (e.g. a fine-grained token with "Metadata: read" on it).
"""

# TODO: maybe implement --merge, to download into an existing analysed/:
# replace the files that are in the bundle, keep the ones that aren't (e.g.
# analysed locally, or removed from the corpus since), and convert only the
# new .jsonl files to .xml (corpus-analysed-jsonl-to-xml.py -f on just those).

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

# the `open` container: anonymous blob read, but no listing, hence
# bundles/<repo>/index.json (written by cloudanalysis)
OPEN_URL = "https://giellacorpusanalysis.blob.core.windows.net/open"
# closed corpora: this gives a download link for one file to whoever may
# read the repo on GitHub (cloudanalysis: src/cloudanalysis/access.py)
ACCESS_URL = "https://ca-access.delightfulocean-49266768.norwayeast.azurecontainerapps.io"
# the GitHub App "GiellaLT corpus download" (public, not a secret): logging
# in through it gives a token that can only see which repos you can read
GITHUB_CLIENT_ID = "Iv23lir6nVxQioBLNaeG"
GITHUB = "https://github.com"
TOKEN_ENV = "CLOUDANALYSIS_GITHUB_TOKEN"
TOKEN_FILE = (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
              / "giella" / "cloudanalysis-download.json")
REVOKE_URL = "https://github.com/settings/apps/authorizations"

REPO_RE = re.compile(r"^corpus-[a-z]{3}(-x-closed|-x-sensitive)?$")
CONVERT_SCRIPT = Path(__file__).resolve().parent / "corpus-analysed-jsonl-to-xml.py"
USER_AGENT = "giella-core cloudanalysis-download.py"


class Error(Exception):
    """A problem to report to the user, without a traceback."""


def say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def shown(url: str) -> str:
    """A URL for messages: without the query, which may be a download link's signature."""
    return url.split("?", 1)[0]


def get(url: str) -> bytes | None:
    """The body of `url`, or None if it isn't there (404)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Error(f"{shown(url)}: {e.code} {e.reason}") from None
    except urllib.error.URLError as e:
        raise Error(f"{shown(url)}: {e.reason}") from None


def get_json(url: str) -> dict | None:
    data = get(url)
    return None if data is None else json.loads(data)


def mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB"


def download(url: str, dest: Path) -> None:
    """Save `url` to `dest`, showing progress on a terminal."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    show = sys.stderr.isatty()
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if show:
                    of = f" of {mb(total)}" if total else ""
                    print(f"\r  downloaded {mb(done)}{of}", end="", file=sys.stderr, flush=True)
            if show:
                print(file=sys.stderr)
            if total and done != total:
                raise Error(f"{shown(url)}: the download stopped after {mb(done)} of {mb(total)}")
    except urllib.error.HTTPError as e:
        raise Error(f"{shown(url)}: {e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise Error(f"{shown(url)}: {getattr(e, 'reason', e)}") from None


# ------------------------------------------------------------ logging in with GitHub


def post_form(url: str, form: dict) -> dict:
    """POST a form to github.com/login/…; GitHub answers 200 + {"error": …} for most problems."""
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST",
                                 headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except ValueError:
            raise Error(f"{url}: {e.code} {e.reason}") from None
    except urllib.error.URLError as e:
        raise Error(f"{url}: {e.reason}") from None


class GitHubLogin:
    """A GitHub token for the person running this: from TOKEN_ENV, or saved, or a new login.

    A login through the App gives a token for 8 hours and a refresh token for
    6 months; a refresh needs only the (public) client id, so no secret is
    anywhere. The saved file is readable by you only.
    """

    def __init__(self):
        self.from_env = bool(os.environ.get(TOKEN_ENV))

    def token(self) -> str:
        if self.from_env:
            return os.environ[TOKEN_ENV]
        saved = self.load()
        now = time.time()

        def valid(expires_at: float | None, margin: float) -> bool:
            return expires_at is None or expires_at > now + margin  # None: doesn't expire

        if saved.get("access_token") and valid(saved.get("expires_at"), 300):
            return saved["access_token"]
        if saved.get("refresh_token") and valid(saved.get("refresh_expires_at"), 60):
            t = post_form(f"{GITHUB}/login/oauth/access_token", {
                "client_id": GITHUB_CLIENT_ID, "grant_type": "refresh_token",
                "refresh_token": saved["refresh_token"]})
            if "access_token" in t:
                return self.save(t)
        return self.login()

    def login(self) -> str:
        """GitHub's device flow: you enter a code at github.com/login/device, we wait."""
        if self.from_env:
            raise Error(f"GitHub doesn't accept the token in ${TOKEN_ENV} (expired or revoked?)")
        if not GITHUB_CLIENT_ID:
            raise Error("downloading closed corpora isn't set up yet: GITHUB_CLIENT_ID is empty "
                        "in this script (see https://github.com/giellalt/cloudanalysis#closed-corpora-admin-setup)")
        if not sys.stdin.isatty():
            say("note: logging in needs you to open a web page; "
                f"in scripts, set ${TOKEN_ENV} instead")
        r = post_form(f"{GITHUB}/login/device/code", {"client_id": GITHUB_CLIENT_ID})
        if "device_code" not in r:
            raise Error(f"GitHub didn't start a login: {r.get('error_description') or r.get('error') or r}")
        say(f"""
Closed corpora can be downloaded by everyone who may read the corpus repo on
GitHub. To check that, log in with GitHub (only this once on this machine):

  1. open      {r['verification_uri']}
  2. enter     {r['user_code']}
  3. click     "Authorize" (the app can only see which repos you can read)

waiting for you … (Ctrl-C to cancel)""")
        interval = int(r.get("interval", 5))
        deadline = time.time() + int(r.get("expires_in", 900))
        while time.time() < deadline:
            time.sleep(interval)
            t = post_form(f"{GITHUB}/login/oauth/access_token", {
                "client_id": GITHUB_CLIENT_ID, "device_code": r["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
            if "access_token" in t:
                say("logged in.\n")
                return self.save(t)
            error = t.get("error")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval = int(t.get("interval", interval + 5))
                continue
            if error == "access_denied":
                raise Error("the login was cancelled on GitHub")
            if error == "device_flow_disabled":
                raise Error("logging in from a terminal (device flow) isn't enabled for the GitHub App yet; "
                            "see https://github.com/giellalt/cloudanalysis#closed-corpora-admin-setup")
            if error != "expired_token":
                raise Error(f"logging in failed: {t.get('error_description') or error or t}")
            break
        raise Error("the code expired before it was entered: run the script again for a new one")

    def load(self) -> dict:
        try:
            return json.loads(TOKEN_FILE.read_text())
        except (OSError, ValueError):
            return {}

    def save(self, t: dict) -> str:
        """Save a token answer from GitHub (only you can read the file). Returns the token."""
        now = time.time()
        saved = {"access_token": t["access_token"],
                 "expires_at": now + t["expires_in"] if t.get("expires_in") else None,
                 "refresh_token": t.get("refresh_token"),
                 "refresh_expires_at": now + t["refresh_token_expires_in"]
                 if t.get("refresh_token_expires_in") else None}
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = TOKEN_FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(saved, f)
        os.replace(tmp, TOKEN_FILE)
        return saved["access_token"]

    def forget(self) -> bool:
        try:
            TOKEN_FILE.unlink()
            return True
        except FileNotFoundError:
            return False


# ------------------------------------------------------------ where the files are


class OpenCorpus:
    """corpus-xxx: the files are public."""

    def url(self, path: str) -> str:
        return f"{OPEN_URL}/{path}"


class ClosedCorpus:
    """corpus-xxx-x-closed: ACCESS_URL gives a link per file, if GitHub says you may read the repo."""

    def __init__(self, repo: str):
        self.repo = repo
        self.github = GitHubLogin()
        self.told_contacting = False
        self.told_login = False

    def url(self, path: str) -> str:
        token = self.github.token()
        if not self.told_contacting:
            # the first request may have to wait for the service to start
            say("Contacting download manager (this may take a few seconds)...")
            self.told_contacting = True
        status, r = self.ask(path, token)
        if status == 401 and not self.github.from_env:
            status, r = self.ask(path, self.github.login())  # revoked, or the App was reinstalled
        if status == 200:
            if not self.told_login and r.get("login"):
                say(f"Checking access...Ok (user {r['login']} on GitHub can see {self.repo})")
                self.told_login = True
            return r["url"]
        if status == 403:
            who = r.get("login") or "your GitHub account"
            raise Error(f"""{who} can't read giellalt/{self.repo} on GitHub, so its analysis can't be downloaded.
  - If you should have access: ask a giellalt admin for read access to the repo.
  - If you do have access: the "GiellaLT corpus download" app may not be installed on
    that repo yet (ask an admin), or you logged in as someone else (--logout, run again).""")
        if status == 401:
            raise Error(f"GitHub doesn't accept the token in ${TOKEN_ENV} (expired or revoked?)"
                        if self.github.from_env else
                        "GitHub didn't accept the new login either; try again later")
        raise Error(f"{ACCESS_URL}: {status} {r.get('error', '')}".rstrip())

    def ask(self, path: str, token: str) -> tuple[int, dict]:
        q = urllib.parse.urlencode({"repo": self.repo, "path": path})
        req = urllib.request.Request(f"{ACCESS_URL}/v1/link?{q}", headers={
            "Authorization": f"Bearer {token}", "User-Agent": USER_AGENT})
        try:
            # long timeout: when nobody has used it for a while, it takes a moment to start
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read())
            except ValueError:
                return e.code, {"error": e.reason}
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise Error(f"{ACCESS_URL}: {getattr(e, 'reason', e)}") from None


# ------------------------------------------------------------ bundles


def extract(archive: Path, repo: str, dest: Path) -> int:
    """Unpack the bundle into `dest` (the new analysed/). Returns the number of analysed files.

    A bundle holds <repo>/manifest.json and <repo>/analysed/…: the manifest
    goes into analysed/ too, so that the repo itself gets no new files.
    """
    n = 0
    with subprocess.Popen(["zstd", "-dcq", str(archive)], stdout=subprocess.PIPE) as z:
        assert z.stdout
        with tarfile.open(fileobj=z.stdout, mode="r|") as tar:
            for m in tar:
                parts = PurePosixPath(m.name).parts
                if (len(parts) < 2 or parts[0] != repo or ".." in parts
                        or not (m.isfile() or m.isdir())):
                    raise Error(f"unexpected file in the bundle: {m.name}")
                if parts[1:] == ("manifest.json",):
                    m.name = "manifest.json"
                elif parts[1] == "analysed" and len(parts) > 2:
                    m.name = "/".join(parts[2:])
                else:
                    raise Error(f"unexpected file in the bundle: {m.name}")
                if hasattr(tarfile, "data_filter"):  # Python 3.12, and some older bug fix releases
                    tar.extract(m, dest, filter="data")
                else:
                    tar.extract(m, dest)
                n += m.isfile() and m.name != "manifest.json"
    if z.returncode:
        raise Error(f"zstd failed (exit code {z.returncode}) unpacking the bundle")
    return n


def describe(m: dict) -> str:
    """One line about a bundle (an index entry)."""
    return (f"{bundle_id(m)}  {m['created'][:16].replace('T', ' ')}  "
            f"{m['files_ok']}/{m['files_total']} files  {mb(m['bytes'])}")


def bundle_id(m: dict) -> str:
    """How a bundle is named in --list and --bundle: a short commit + the analyser key."""
    return f"{m['commit'][:12]}-{m['key']}"


def entry_from_manifest(m: dict) -> dict:
    """The fields of an index entry, from a manifest.json (minus the size)."""
    return {"name": f"{m['commit']}-{m['analyser']['key']}", "commit": m["commit"],
            "key": m["analyser"]["key"], "created": m["created"],
            "files_ok": m["files"]["ok"], "files_total": m["files"]["total"]}


def find_bundle(index: list[dict], wanted: str) -> dict:
    """The bundle that `wanted` (COMMIT or COMMIT-KEY, both may be shortened) names."""
    commit, _, key = wanted.partition("-")
    found = [e for e in index if e["commit"].startswith(commit) and e["key"].startswith(key)]
    if not found:
        raise Error(f"no analysis {wanted!r}: see --list")
    if len(found) > 1:
        raise Error(f"{wanted!r} could be any of these, give more of it:\n"
                    + "\n".join(f"  {bundle_id(e)}" for e in found))
    return found[0]


def checked_out_commit() -> str | None:
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def cmd_list(repo: str, src) -> int:
    index = get_json(src.url(f"bundles/{repo}/index.json"))
    if index is not None:
        bundles = index["bundles"]
        if not bundles:
            raise Error(f"{repo} hasn't been analysed yet")
        print(f"{repo}: {len(bundles)} analyses, newest first")
        for i, e in enumerate(bundles):
            print(f"  {describe(e)}" + ("  (latest)" if i == 0 else ""))
        print(f"\ndownload an older one with: {Path(sys.argv[0]).name} --bundle ID")
        return 0
    m = get_json(src.url(f"latest/{repo}.json"))
    if m is None:
        raise Error(f"{repo} hasn't been analysed yet")
    e = entry_from_manifest(m)
    print(f"{repo}: no list of its analyses is published (yet), only the latest one:")
    print(f"  {bundle_id(e)}  {e['created'][:16].replace('T', ' ')}  "
          f"{e['files_ok']}/{e['files_total']} files  (latest)")
    return 0


def cmd_download(repo: str, src, wanted: str | None, convert: bool) -> int:
    if shutil.which("zstd") is None:
        raise Error("zstd isn't installed (it unpacks the download): install it first, "
                    "e.g. `brew install zstd` or `apt install zstd`")
    if wanted is None:
        m = get_json(src.url(f"latest/{repo}.json"))
        if m is None:
            raise Error(f"{repo} hasn't been analysed yet")
        e = entry_from_manifest(m)
        path = f"latest/{repo}.tar.zst"
    else:
        index = get_json(src.url(f"bundles/{repo}/index.json"))
        if index is None:
            raise Error(f"no list of the analyses of {repo} is published (yet): "
                        "only the latest one can be downloaded (without --bundle)")
        e = find_bundle(index["bundles"], wanted)
        path = f"bundles/{repo}/{e['name']}.tar.zst"

    say(f"{repo}: the analysis of commit {e['commit'][:12]} "
        f"({e['created'][:10]}, {e['files_ok']}/{e['files_total']} files analysed)")
    head = checked_out_commit()
    if head and head != e["commit"]:
        say(f"  note: you have commit {head[:12]} checked out, so converted/ may differ "
            "from what was analysed")

    # everything goes into a directory next to analysed/ first, so that an
    # interrupted download leaves nothing behind (and the next try can start)
    staging = Path(tempfile.mkdtemp(prefix=".analysed-download-", dir="."))
    try:
        archive = staging / "bundle.tar.zst"
        download(src.url(path), archive)
        n = extract(archive, repo, staging / "analysed")
        if os.path.lexists("analysed"):  # made while we were downloading
            raise Error("analysed/ already exists, aborting")
        os.rename(staging / "analysed", "analysed")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    say(f"  → analysed/: {n} analysed files, and manifest.json")

    if not convert:
        return 0
    manifest = json.loads(Path("analysed/manifest.json").read_text())
    if manifest.get("analysed_format") != "runner-jsonl-1":
        # analysed before the runner (before 2026-11-27): already .xml files
        say("  (an older analysis, in the .xml format already: nothing to convert)")
        return 0
    if not CONVERT_SCRIPT.is_file():
        say(f"warning: {CONVERT_SCRIPT} is missing, so the .jsonl files were not converted to .xml")
        return 0
    say("converting the .jsonl files to .xml:")
    r = subprocess.run([sys.executable, str(CONVERT_SCRIPT), "analysed"])
    if r.returncode:
        say(f"warning: {CONVERT_SCRIPT.name} failed (exit code {r.returncode}); "
            "the .jsonl files are all there")
    return r.returncode


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Download the cloud analysis of the corpus repo you are standing in "
                    "(corpus-xxx or corpus-xxx-x-closed) into analysed/, and convert it to .xml.",
        epilog="Example: cd corpus-sme && cloudanalysis-download.py")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--list", action="store_true", help="list the analyses that can be downloaded")
    what.add_argument("--bundle", metavar="ID",
                      help="download this analysis instead of the newest (an ID from --list; "
                           "the start of it is enough)")
    what.add_argument("--login", action="store_true",
                      help="log in with GitHub now (closed corpora; otherwise it happens when needed)")
    what.add_argument("--logout", action="store_true",
                      help=f"forget the GitHub login (the token saved in {TOKEN_FILE})")
    ap.add_argument("--no-convert", action="store_true",
                    help="only download the .jsonl files, don't convert them to .xml")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    if args.logout:
        forgotten = GitHubLogin().forget()
        say(f"{'forgot the GitHub login' if forgotten else 'not logged in'} ({TOKEN_FILE}).\n"
            f"To also take back the app's access on GitHub's side: {REVOKE_URL}")
        return 0
    if args.login:
        GitHubLogin().login()
        return 0
    repo = Path.cwd().name
    if not REPO_RE.match(repo):
        raise Error(f"run this in a corpus repo: a directory named corpus-xxx or "
                    f"corpus-xxx-x-closed (this one is {repo!r})")
    src = OpenCorpus() if repo.count("-") == 1 else ClosedCorpus(repo)
    if args.list:
        return cmd_list(repo, src)
    if os.path.lexists("analysed"):
        raise Error("analysed/ already exists, aborting")
    return cmd_download(repo, src, args.bundle, not args.no_convert)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Error as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
