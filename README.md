# giella-core

Build tools and build support files as well as developer support tools for the
GiellaLT repositories.

This repo is required by all other GiellaLT repos, and will be cloned
automatically when running `./autogen.sh` in a `lang` repo for the first time.

Some further documentation can be found on
[the project site](https://giellalt.github.io/giella-core).

## Requirements

* `uconv` from ICU, used to convert unicodes in builds
    * on Debian / ubuntu `apt install icu-devtools`
    * on Mac OS X homebrew `brew install icu4c`
* HFST
    * `make dhfst-spellers` and the grammar checkers' `bundle.drb` need one that
      writes DHFST, which is [the Rust HFST](https://github.com/divvun/hfst-rs),
      and `bundle.drb` also a
      [divvun-runtime](https://github.com/divvun/divvun-runtime) that reads it.
      Without them `make` says so and builds everything else
