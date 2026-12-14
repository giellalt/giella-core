#!/usr/bin/env python3
"""Write modes files for the pipelines of a divvun-runtime grammar checker.

A modes file is a small shell script that runs one pipeline up to, and
including, one of its steps, and prints that step's output:

    echo "Mun lean dás." | modes/sme-gram_10_gramcheck.mode

Each pipeline gets one file per step, named
<pipeline>_<NN>_<step>.mode, where NN is the step's position in the
pipeline. They are the divvun-runtime counterpart of the files divvun-gen-sh
writes from pipespec.xml for divvun-checker, and can share a directory with
them.

The pipelines are read from the definition `divvun-runtime dump-ast` prints
for a pipeline.ts, given as a file or as - for standard input:

    divvun-runtime dump-ast pipeline.ts > pipeline-definition.json
    divvun-runtime-modes.py -d modes pipeline-definition.json

The modes files find the pipeline in the directory above the one they are
written to, so write them to a directory beside pipeline.ts. The files
written are listed in .divvun-runtime-modes in that directory, and those a
previous run listed but this one does not write are removed, so that a step
that has been renamed or taken out of the pipeline leaves no file behind.
Other files in the directory are left alone.
"""
import argparse
import json
import os
import shlex
import sys
from pathlib import Path

# The file, in the modes directory, that lists the modes files this script
# wrote there.
MANIFEST = ".divvun-runtime-modes"


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "definition",
        help="pipeline definition from `divvun-runtime dump-ast`, or - for stdin",
    )
    parser.add_argument(
        "-d",
        "--modes-dir",
        required=True,
        type=Path,
        help="directory to write the modes files to",
    )
    parser.add_argument(
        "-r",
        "--runtime",
        default="divvun-runtime",
        help="divvun-runtime command the modes files run (default: %(default)s)",
    )
    return parser.parse_args()


def read_definition(source):
    if source == "-":
        text = sys.stdin.read()
    else:
        text = Path(source).read_text(encoding="utf-8")
    try:
        definition = json.loads(text)
    except ValueError as error:
        sys.exit(f"{source}: not a pipeline definition: {error}")
    pipelines = definition.get("pipelines") if isinstance(definition, dict) else None
    if not pipelines:
        sys.exit(f"{source}: the definition names no pipelines")
    return pipelines


def check_name(kind, name):
    """A pipeline or step name goes into a file name, so it may not leave the
    modes directory or hide the file."""
    if not name or "/" in name or "\0" in name or name.startswith("."):
        sys.exit(f"{kind} name {name!r} cannot be part of a file name")


def mode_script(runtime, pipeline, step):
    # The output goes through cat so that divvun-runtime does not colour it
    # when the modes file is run in a terminal. The pipeline was type-checked
    # when the bundle was built, so the modes files skip `deno check`.
    # divvun-runtime logs at level info unless RUST_LOG says otherwise; the
    # modes files make that warn, so that only warnings and errors are
    # logged, unless RUST_LOG is set by whoever runs them.
    return (
        "#!/bin/sh\n"
        'RUST_LOG="${RUST_LOG:-warn}"'
        f" {shlex.quote(runtime)} run --skip-check"
        ' --path "$(dirname "$0")/.."'
        f" --pipeline {shlex.quote(pipeline)}"
        f" --break-after {shlex.quote(step)}"
        ' "$@" | cat\n'
    )


def modes(pipelines, runtime):
    """The modes files for every step of every pipeline, by file name."""
    files = {}
    for pipeline_name, pipeline in pipelines.items():
        check_name("pipeline", pipeline_name)
        for index, step in enumerate(pipeline.get("commands", {})):
            check_name("step", step)
            filename = f"{pipeline_name}_{index:02d}_{step}.mode"
            if filename in files:
                sys.exit(f"two modes files would be named {filename}")
            files[filename] = mode_script(runtime, pipeline_name, step)
    return files


def write_modes(modes_dir, files):
    modes_dir.mkdir(parents=True, exist_ok=True)
    manifest = modes_dir / MANIFEST
    if manifest.exists():
        for name in manifest.read_text(encoding="utf-8").split("\n"):
            # Only remove what the manifest can have listed: a modes file
            # directly in this directory.
            if name in files or not name.endswith(".mode") or "/" in name:
                continue
            try:
                (modes_dir / name).unlink()
            except FileNotFoundError:
                pass
    for filename, contents in sorted(files.items()):
        mode_file = modes_dir / filename
        # Write to a new file and move it in place, so that a modes file
        # that is running while it is written is never seen half done.
        partial = modes_dir / f".{filename}.tmp"
        partial.write_text(contents, encoding="utf-8")
        partial.chmod(0o755)
        os.replace(partial, mode_file)
    # Written last, and every time, so that make can use it as the target
    # that stands for all the modes files.
    manifest.write_text("".join(f"{name}\n" for name in sorted(files)), encoding="utf-8")


def main():
    args = parse_args()
    files = modes(read_definition(args.definition), args.runtime)
    write_modes(args.modes_dir, files)
    print(f"Wrote {len(files)} modes files to {args.modes_dir}")


if __name__ == "__main__":
    main()
