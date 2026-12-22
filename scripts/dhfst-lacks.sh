#!/bin/sh

# DHFST spellers need tools that many GiellaLT installations do not have. Say
# in one line what is missing here, and where to get it. Nothing is printed,
# and the exit status is 0, when everything needed is there.

print_usage() {
    echo "Usage: $0 HFST-FST2FST [DIVVUN-RUNTIME]"
    echo "Print which tools for DHFST spellers are missing or too old."
    echo
    echo "  HFST-FST2FST      The hfst-fst2fst to check: it must write DHFST."
    echo "  DIVVUN-RUNTIME    The divvun-runtime to check, for bundles with"
    echo "                    DHFST spellers: its spell.suggest must read them."
}

if test $# -lt 1 || test $# -gt 2 ; then
    print_usage >&2
    exit 2
fi

lacks=

if ! "$1" --help 2>/dev/null | grep -q dhfst ; then
    lacks="an HFST that writes DHFST, which $1 does not (install the Rust one: https://github.com/divvun/hfst-rs)"
fi

if test -n "${2-}" ; then
    # The bindings it generates are the runtime's own word on what it takes:
    # spell.suggest had no config before it could read DHFST.
    dir=$(mktemp -d) || exit 2
    trap 'rm -rf "$dir"' EXIT
    if ! "$2" sync "$dir" >/dev/null 2>&1 ; then
        lacks="${lacks:+$lacks, and }a divvun-runtime that runs, which $2 does not (try $2 sync in an empty directory)"
    elif ! grep -q SpellerConfig "$dir/.divvun-rt/spell.ts" 2>/dev/null ; then
        lacks="${lacks:+$lacks, and }a divvun-runtime that reads DHFST spellers, which $2 does not (update it: https://github.com/divvun/divvun-runtime)"
    fi
fi

test -z "$lacks" && exit 0
echo "$lacks"
exit 1
