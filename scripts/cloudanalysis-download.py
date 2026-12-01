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
Closed corpora (corpus-xxx-x-closed) aren't supported yet.
"""

# TODO: maybe implement --merge, to download into an existing analysed/:
# replace the files that are in the bundle, keep the ones that aren't (e.g.
# analysed locally, or removed from the corpus since), and convert only the
# new .jsonl files to .xml (corpus-analysed-jsonl-to-xml.py -f on just those).

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

# the `open` container: anonymous blob read, but no listing, hence
# bundles/<repo>/index.json (written by cloudanalysis)
OPEN_URL = "https://giellacorpusanalysis.blob.core.windows.net/open"
REPO_RE = re.compile(r"^corpus-[a-z]{3}(-x-closed)?$")
CONVERT_SCRIPT = Path(__file__).resolve().parent / "corpus-analysed-jsonl-to-xml.py"
USER_AGENT = "giella-core cloudanalysis-download.py"


class Error(Exception):
    """A problem to report to the user, without a traceback."""


def get(url: str) -> bytes | None:
    """The body of `url`, or None if it isn't there (404)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Error(f"{url}: {e.code} {e.reason}") from None
    except urllib.error.URLError as e:
        raise Error(f"{url}: {e.reason}") from None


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
                raise Error(f"{url}: the download stopped after {mb(done)} of {mb(total)}")
    except urllib.error.HTTPError as e:
        raise Error(f"{url}: {e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise Error(f"{url}: {getattr(e, 'reason', e)}") from None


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


def cmd_list(repo: str) -> int:
    index = get_json(f"{OPEN_URL}/bundles/{repo}/index.json")
    if index is not None:
        bundles = index["bundles"]
        if not bundles:
            raise Error(f"{repo} hasn't been analysed yet")
        print(f"{repo}: {len(bundles)} analyses, newest first")
        for i, e in enumerate(bundles):
            print(f"  {describe(e)}" + ("  (latest)" if i == 0 else ""))
        print(f"\ndownload an older one with: {Path(sys.argv[0]).name} --bundle ID")
        return 0
    m = get_json(f"{OPEN_URL}/latest/{repo}.json")
    if m is None:
        raise Error(f"{repo} hasn't been analysed yet")
    e = entry_from_manifest(m)
    print(f"{repo}: no list of its analyses is published (yet), only the latest one:")
    print(f"  {bundle_id(e)}  {e['created'][:16].replace('T', ' ')}  "
          f"{e['files_ok']}/{e['files_total']} files  (latest)")
    return 0


def cmd_download(repo: str, wanted: str | None, convert: bool) -> int:
    if shutil.which("zstd") is None:
        raise Error("zstd isn't installed (it unpacks the download): install it first, "
                    "e.g. `brew install zstd` or `apt install zstd`")
    if wanted is None:
        m = get_json(f"{OPEN_URL}/latest/{repo}.json")
        if m is None:
            raise Error(f"{repo} hasn't been analysed yet")
        e = entry_from_manifest(m)
        url = f"{OPEN_URL}/latest/{repo}.tar.zst"
    else:
        index = get_json(f"{OPEN_URL}/bundles/{repo}/index.json")
        if index is None:
            raise Error(f"no list of the analyses of {repo} is published (yet): "
                        "only the latest one can be downloaded (without --bundle)")
        e = find_bundle(index["bundles"], wanted)
        url = f"{OPEN_URL}/bundles/{repo}/{e['name']}.tar.zst"

    print(f"{repo}: the analysis of commit {e['commit'][:12]} "
          f"({e['created'][:10]}, {e['files_ok']}/{e['files_total']} files analysed)", file=sys.stderr)
    head = checked_out_commit()
    if head and head != e["commit"]:
        print(f"  note: you have commit {head[:12]} checked out, so converted/ may differ "
              "from what was analysed", file=sys.stderr)

    # everything goes into a directory next to analysed/ first, so that an
    # interrupted download leaves nothing behind (and the next try can start)
    staging = Path(tempfile.mkdtemp(prefix=".analysed-download-", dir="."))
    try:
        archive = staging / "bundle.tar.zst"
        download(url, archive)
        n = extract(archive, repo, staging / "analysed")
        if os.path.lexists("analysed"):  # made while we were downloading
            raise Error("analysed/ already exists, aborting")
        os.rename(staging / "analysed", "analysed")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    print(f"  → analysed/: {n} analysed files, and manifest.json", file=sys.stderr)

    if not convert:
        return 0
    manifest = json.loads(Path("analysed/manifest.json").read_text())
    if manifest.get("analysed_format") != "runner-jsonl-1":
        # analysed before the runner (before 2026-11-27): already .xml files
        print("  (an older analysis, in the .xml format already: nothing to convert)", file=sys.stderr)
        return 0
    if not CONVERT_SCRIPT.is_file():
        print(f"warning: {CONVERT_SCRIPT} is missing, so the .jsonl files were not "
              "converted to .xml", file=sys.stderr)
        return 0
    print("converting the .jsonl files to .xml:", file=sys.stderr)
    r = subprocess.run([sys.executable, str(CONVERT_SCRIPT), "analysed"])
    if r.returncode:
        print(f"warning: {CONVERT_SCRIPT.name} failed (exit code {r.returncode}); "
              "the .jsonl files are all there", file=sys.stderr)
    return r.returncode


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Download the cloud analysis of the corpus repo you are standing in "
                    "(corpus-xxx) into analysed/, and convert it to .xml.",
        epilog="Example: cd corpus-sme && cloudanalysis-download.py")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--list", action="store_true", help="list the analyses that can be downloaded")
    what.add_argument("--bundle", metavar="ID",
                      help="download this analysis instead of the newest (an ID from --list; "
                           "the start of it is enough)")
    ap.add_argument("--no-convert", action="store_true",
                    help="only download the .jsonl files, don't convert them to .xml")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    repo = Path.cwd().name
    if not REPO_RE.match(repo):
        raise Error(f"run this in a corpus repo: a directory named corpus-xxx or "
                    f"corpus-xxx-x-closed (this one is {repo!r})")
    if repo.endswith("-x-closed"):
        raise Error(f"{repo} is a closed corpus: downloading those isn't supported yet")
    if args.list:
        return cmd_list(repo)
    if os.path.lexists("analysed"):
        raise Error("analysed/ already exists, aborting")
    return cmd_download(repo, args.bundle, not args.no_convert)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Error as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
