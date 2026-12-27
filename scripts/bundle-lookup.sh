#!/bin/sh

# Put a lookup transducer (.hfst / .hfstol) among the files of a .drb bundle,
# as DHFST type 4 where the tools here write and read that: the tables are
# bit-packed and read in place from the memory map, several times smaller and
# faster. Error models (errmodel.*) and older tools keep the file as it is.

print_usage() {
    echo "Usage: $0 HFST-FST2FST DIVVUN-RUNTIME TRANSDUCER OUTPUT"
    echo "Write lookup TRANSDUCER to OUTPUT for a .drb."
}

if test $# -ne 4 ; then
    print_usage >&2
    exit 2
fi

case "$(basename "$3")" in
    errmodel.*)
        cp -f "$3" "$4"
        exit 0
        ;;
esac

writes_dhfst() {
    "$1" --help 2>/dev/null | grep -q -- '--dhfst-type.*lookup'
}

# divvun-runtime reads DHFST type 4 lookup transducers from 0.4.4.
reads_dhfst() {
    "$1" --version 2>/dev/null | sed -n 's/^Divvun Runtime v//p' \
        | awk -F '[.]' '{ exit !($1 > 0 || $2 > 4 || ($2 == 4 && $3 + 0 >= 4)) }
                        END { if (NR == 0) exit 1 }'
}

if writes_dhfst "$1" && reads_dhfst "$2" ; then
    "$1" -f dhfst --dhfst-type lookup -i "$3" -o "$4.tmp" \
        && mv -f "$4.tmp" "$4"
else
    cp -f "$3" "$4"
fi
