#!/usr/bin/env python3
"""Convert analysed corpus files from .jsonl to the old .xml format.

The analysed files from cloudanalysis are ".jsonl" (JSON lines) files.
The first line is a header line, and looks like this:

    {"document": {"lang": "sme", "analysed_lang": "sme", "header": "<header>…</header>"}}

Then follows many lines of sentences, one line per sentence, looking like so:

    {"p": 0, "s": [cohort, …]}

"p" is the paragraph number, cohort is vislcg3's JSONL:

    {"w": word form, "ds": n, "dp": head, "rs": [{"l": lemma, "ts": [tags], "s": {sub-reading}}]}

This script writes `analysed/…/x.html.xml` next to each corresponding `.jsonl`,
in the format that `analyse_corpus` used to write, and that `ccat --dep` reads:

    <document xml:lang="sme" id="no_id"><header>…</header>
    <body><dependency><![CDATA["<Mun>"
    	"mun" Pron Pers Sg1 Nom <W:0.0> @SUBJ> #1->2
    …]]></dependency></body></document>

Each paragraph ends in a `"<¶>"` cohort, as before. The whitespace between
words (the `:` lines of the old files) isn't in the .jsonl files, so it
isn't in the .xml files either.

Arguments are analysed/ directories, directories below them, or single
.jsonl files, for example (standing in the giellalt directory):

    corpus-analysed-jsonl-to-xml.py corpus-*/analysed
    corpus-analysed-jsonl-to-xml.py corpus-sme/analysed/news
    corpus-analysed-jsonl-to-xml.py corpus-sme/analysed/news/x.html.jsonl

Existing .xml files are left alone unless -f/--force is given.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

PILCROW = '"<¶>"\n\t"¶" CLB #{n}->{n}\n:\\n'


def render_reading(reading: dict, dep: str, depth: int, out: list[str]) -> None:
    indent = "\t" * depth
    lemma = reading["l"]
    tags = list(reading.get("ts", []))  # a copy, so the reading itself isn't changed
    tags.append(dep)  # the dependency is the last tag
    tags = " ".join(tags)
    out.append(f'{indent}"{lemma}" {tags}')
    if "s" in reading:
        render_reading(reading["s"], dep, depth + 1, out)


def render_sentence(cohorts: list[dict], out: list[str]) -> int:
    """Append the sentence as giella-cg text; return the last cohort number."""
    ds = 0
    for c in cohorts:
        ds = c["ds"]
        dep = f"#{ds}->{c.get('dp', ds)}"
        out.append(f'"<{c["w"]}>"')
        for r in c["rs"]:
            render_reading(r, dep, 1, out)
    return ds


def parse_header(line: str) -> dict | None:
    """The first line's "document" object, or None if it isn't one."""
    try:
        doc = json.loads(line)["document"]
        header, lang = doc["header"], doc["lang"]
    except (ValueError, KeyError, TypeError):
        return None
    if not (isinstance(header, str) and isinstance(lang, str)):
        return None
    return doc


def convert(path: Path, dest: Path) -> bool:
    """Convert one file. Returns False if it isn't an analysed .jsonl file.

    Raises OSError if a file can't be read or written.
    """
    with open(path) as f:
        doc = parse_header(f.readline())
        if doc is None:
            return False
        out: list[str] = []
        para, last = None, 0
        for line in f:
            try:
                sent = json.loads(line)
                p, cohorts = sent["p"], sent["s"]
                if para is not None and p != para:
                    out.append(PILCROW.format(n=last + 1))
                para = p
                last = render_sentence(cohorts, out)
            except (ValueError, KeyError, TypeError, AttributeError):
                return False
        if para is not None:
            out.append(PILCROW.format(n=last + 1))
    text = ("\n".join(out) + "\n").replace("]]>", "]]]]><![CDATA[>")
    lang = doc["lang"].replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    xml = ("<?xml version='1.0' encoding='utf8'?>\n"
           f'<document xml:lang="{lang}" id="no_id">{doc["header"]}\n'
           f"<body><dependency><![CDATA[{text}]]></dependency></body></document>\n")
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        tmp.write_text(xml)
        os.replace(tmp, dest)
    except (OSError, KeyboardInterrupt):
        # don't leave a half-written .tmp file behind (on Ctrl-C too)
        tmp.unlink(missing_ok=True)
        raise
    return True


def xml_path(path: Path) -> Path:
    return path.with_suffix(".xml")  # x.html.jsonl → x.html.xml


def work(path: Path) -> str | None:
    """Convert a file; return an error message, or None."""
    try:
        if not convert(path, xml_path(path)):
            return f"{path}: doesn't look like an analysed corpus .jsonl file, not converted"
    except (OSError, UnicodeDecodeError) as e:
        return f"{path}: {e}"


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def parse_args() -> argparse.Namespace:
    cpus = os.cpu_count()

    def jobs(value: str) -> int:
        try:
            n = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a whole number: {value!r}") from None
        if n < 1:
            raise argparse.ArgumentTypeError(f"must be at least 1, not {n}")
        if cpus is not None and n > cpus:
            raise argparse.ArgumentTypeError(f"must be at most {cpus} (the number of CPUs), not {n}")
        return n

    ap = argparse.ArgumentParser(
        description="Convert analysed corpus files (.jsonl) to the old .xml format, "
                    "so that ccat --dep can read them.",
        epilog="Example: corpus-analysed-jsonl-to-xml.py corpus-*/analysed")
    ap.add_argument("paths", nargs="+", type=Path, metavar="PATH",
                    help="an analysed/ directory, a directory below it, or a .jsonl file")
    ap.add_argument("-f", "--force", action="store_true", help="overwrite existing .xml files")
    ap.add_argument("-j", "--jobs", type=jobs,
                    help="files converted in parallel (default: the number of CPUs)")
    args = ap.parse_args()
    if args.jobs is None:
        if cpus is None:
            print("warn: cpu count not available, forcing job count to 1 (serial execution)",
                  file=sys.stderr)
        args.jobs = cpus or 1
    return args


def main() -> int:
    args = parse_args()
    total_skipped, ret = 0, 0
    with ProcessPoolExecutor(args.jobs) as pool:
        for arg in args.paths:
            if arg.is_dir():
                files = sorted(p for p in arg.rglob("*.jsonl") if p.is_file())
            elif arg.is_file():
                files = [arg]
            else:
                print(f"{arg}: no such file or directory", file=sys.stderr)
                ret = 1
                continue
            todo = files if args.force else [p for p in files if not xml_path(p).exists()]
            skipped = len(files) - len(todo)
            errors = [e for e in pool.map(work, todo, chunksize=16) if e]
            for e in errors:
                print(e, file=sys.stderr)
            summary = f"{arg}: {plural(len(todo) - len(errors), 'file')} converted"
            if skipped:
                summary += f", {skipped} skipped (already converted)"
            if errors:
                summary += f", {len(errors)} failed"
            print(summary, flush=True)
            total_skipped += skipped
            if errors:
                ret = 1
    if total_skipped:
        print(f"\nhint: {plural(total_skipped, 'file')} {'was' if total_skipped == 1 else 'were'} "
              "skipped because they were already converted. Use -f (--force) to overwrite them.")
    return ret


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # 130 (128 + SIGINT) is the usual exit code for a program stopped with Ctrl-C
        sys.exit(130)
