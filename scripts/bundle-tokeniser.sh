#!/bin/sh

# Put a tokeniser among the files of a .drb bundle, as DHFST where the tools
# here write and read that: the states then share the arcs they repeat, and the
# file is many times smaller. Older tools get it as it is.

print_usage() {
    echo "Usage: $0 HFST-FST2FST DIVVUN-RUNTIME TOKENISER OUTPUT"
    echo "Write TOKENISER, made by hfst-pmatch2fst, to OUTPUT for a .drb."
}

if test $# -ne 4 ; then
    print_usage >&2
    exit 2
fi

writes_dhfst() {
    "$1" --help 2>/dev/null | grep -q tokeniser
}

# divvun-runtime reads such a tokeniser from 0.4.3.
reads_dhfst() {
    "$1" --version 2>/dev/null | sed -n 's/^Divvun Runtime v//p' \
        | awk -F '[.]' '{ exit !($1 > 0 || $2 > 4 || ($2 == 4 && $3 + 0 >= 3)) }
                        END { if (NR == 0) exit 1 }'
}

if writes_dhfst "$1" && reads_dhfst "$2" ; then
    "$1" -f dhfst --dhfst-type tokeniser -i "$3" -o "$4.tmp" \
        && mv -f "$4.tmp" "$4"
else
    cp -f "$3" "$4"
fi
