#!/bin/sh
# Run the pinned release checks from any directory. See README for prerequisites.
set -eu
# The plain-text comparisons parse diagnostics. The pretty suite sets color
# variables explicitly for each case.
unset FORCE_COLOR
cd "$(dirname "$0")/.."
jobs=${JOBS:-3}
if [ "$(git -C .cache/upstream rev-parse HEAD)" != 715a8bf8d11b6ffac48be74167ea8caefa09e7a7 ] ||
   [ "$(node -p "require('./.cache/reference/node_modules/typescript/package.json').version")" != 7.1.2 ]; then
    echo 'Install the TypeScript 7.1.2 sources and reference CLI as described in README.md.' >&2
    exit 1
fi

blood check
blood lint
blood test
binary=.cache/tsbl
blood build --release -o "$binary"
for suite in cli modules mappers config_roots library_listing; do
    python3 "tests/$suite.py" "$binary"
done
python3 tests/pretty.py "$binary" .cache/reference/node_modules/.bin/tsc
python3 tests/show_config.py "$binary" .cache/reference/node_modules/.bin/tsc
python3 tests/upstream_test.py
python3 bench/projects/compare_test.py
python3 bench/projects/boat_test.py
python3 tests/upstream.py "$binary" --jobs "$jobs"
python3 tests/skipped_cli.py "$binary" --jobs "$jobs"
python3 tests/declarations.py --reference --show 10 --jobs "$jobs"
for suite in isolated interop declaration_maps jsx_emit emit commonjs downlevel; do
    python3 "tests/$suite.py" "$binary" --jobs "$jobs"
done
python3 tests/sourcemaps.py --emitted "$binary" --jobs "$jobs"
python3 tests/declaration_maps.py "$binary" --corpus --verbose --jobs "$jobs"
