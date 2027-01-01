# Project type checks on Boat

[Chart](report.html) · [Raw samples](results.json) · [Run metadata](results.meta.json) · [Initial attempts](initial.json) · [Revisions and entry points](repos.json) · [Earlier GitHub size ranking](../README.md)

This suite checks one project per checkout with its dependencies installed. [Microsoft's native port announcement](https://devblogs.microsoft.com/typescript/typescript-native-port/) includes VS Code, Playwright and TypeORM. We took those three plus T3 Code, Drizzle ORM, date-fns and XState from [Oxc's tsrs project list](https://github.com/oxc-project/tsrs/blob/4e41eb73ea829ccc69af899fa52b660dc48e3ae6/bench/projects.json). The tRPC and Excalidraw pins come from [pingdotgg's benchmark apps](https://github.com/pingdotgg/ts-rust/tree/8ff1f8db21d4bd6d0aea28e3b28da1c7883b3fe5/scripts/bench-apps). Vitest's core package is an additional workload. Our machine, software versions and setup differ from published runs.

## Diagnostic parity

TSBL `6f4ef28` matched TypeScript 7.1.2 on [all 13 pinned projects](diagnostics.json). Both compilers loaded the same 21,294 first-party files and reported the same 463 diagnostics, including continuation lines and repeated messages. The ten timed projects account for 18,739 files and 433 diagnostics. Zod, Valibot and ArkType add 2,555 files, including all 575 type-test files, and 30 diagnostics. Each comparison covers the selected project configuration.

The Linux release binary built with Blood 0.0.28 had SHA-256 `b809f5e2dd77e1dcc6d0f2b857a503dd4dd837b20f4c985e79cdc4236fc0fccf`. This run used a fork of a [prepared sandbox](#run-a-revision-on-a-disposable-boat-sandbox) with the ten timed repositories installed. The runner verified their revisions, installed the three additional packages and ran the comparison on the fork.

```bash
python3 bench/projects/boat.py --prepared-sandbox "$PREPARED_ID" --ref 6f4ef28 --timeout 1650 compare \
  t3code vitest playwright typeorm trpc excalidraw drizzle-orm date-fns xstate vscode \
  zod valibot arktype
```

## How to read the chart

Each command runs from the repository root with `--noEmit -p <config>`. The runner requests `--pretty false` from all four compilers so that color settings cannot affect diagnostic counts. The runner checks that each timed process repeats its warm-up diagnostics and exit code.

There is one warm-up, then four fresh processes per compiler in balanced order. Each compiler appears once per position and once after each other compiler within rounds. Incremental projects use a fresh build-info file each time. TSBL has no persistent incremental state.

The Linux helper uses a monotonic clock and wait4. CPU time includes user and system time on all threads. Peak RSS is the high-water mark of resident memory for one process. The chart uses the median of each metric. A failed warm-up, including a signal or missing project, gets no timing bar. Its recorded high-water mark is only a lower bound on what a complete check might need.

The file counts come from TypeScript's `--listFilesOnly`. Project files exclude dependencies under node_modules and files outside the checkout. The timed harness compares first lines of errors including position, code, message and multiplicity. The [separate comparison](diagnostics.json) also checks continuation lines for TSBL.

## Results and limitations

All four compilers completed every project, loaded the same 18,739 first-party paths and matched all 433 TypeScript error headers. The TSBL binary timed here has the same SHA-256 digest as the binary used for the complete diagnostic comparison on `48f2a14`. Dependency lists differ. TSBL uses a generated library index and models only some standard library members.

On the first T3 Code run, pingdotgg's CLI also reported 31 Effect diagnostics. The recorded run disables the plugin in both the server config and its shared base for every compiler. No diagnostics were filtered out.

| Compiler | Wall seconds | CPU seconds | Highest median peak RSS in MiB |
| --- | ---: | ---: | ---: |
| TypeScript 7.1.2 | 22.195 | 77.311 | 4,465 |
| Oxc tsrs 7.1.0 | 7.626 | 25.310 | 1,701 |
| pingdotgg tsc-rs 0.9.1 | 5.023 | 17.591 | 2,259 |
| TSBL built with Blood 0.0.28 | 339.139 | 339.080 | 4,879 |

Wall and CPU totals sum the ten project medians. Memory is the maximum of the ten median high-water marks. Each process had a 1,450-second limit. The report retains individual results for every project.

T3 Code (137.9 s), VS Code (78.0 s) and XState (49.6 s) account for 78% of TSBL wall time. TSBL averaged about one CPU core in use across these checks. TypeScript averaged 3.5 cores. TSBL took 15.3 times as long as TypeScript and used 4.4 times as much CPU time.

## Earlier runs

On revision `3f11172`, TSBL matched all 433 error headers. The ten medians added up to 398.689 wall seconds and 398.607 CPU seconds. The highest median peak RSS was 4,843 MiB. Commit `c7f153d` preserves that run. Differences in host speed affect both TSBL and the comparison compilers.

On revision `2198a8f`, TSBL matched 430 of 433 headers, emitted 967 extra errors and took 1,004.676 wall seconds. Commit `7c1345a` preserves those samples. The machines ran at different speeds, so the change in wall time includes variation in host performance.

On revision `e0abc6e`, eight projects completed on every compiler. TSBL matched 342 of 423 error headers for those projects. The previous report and samples are available in commit `0a62f05`.

The [initial run](initial.json) used a 180-second process limit. The outer Boat command expired during XState, so XState restarted from its warm-up. T3 Code and VS Code exceeded 180 seconds in TSBL. We repeated each whole project with a 720-second limit for all four tools. T3 Code completed. VS Code timed out again. Drizzle ORM failed with signal 11 and [failed again with a 64 MiB stack](drizzle-stack.json). A timeout records no partial timing or error count. The zero in its raw error field is a placeholder.

The [post-fix Drizzle preflight](drizzle-check.json) used `bc8fd41` and the default stack limit on the same machine and checkout. It listed the same 449 first-party files and exceeded 180 seconds without reproducing the earlier crash. This was a warm-up only and contributes no timed samples. To repeat it, build that compiler revision in a separate directory, replace the scratch `tsbl` executable, then run `python3 run.py --preflight --output drizzle-check.json drizzle-orm` from the scratch benchmark directory.

## Run a revision on a disposable Boat sandbox

Set `TSBL_BOAT_SNAPSHOT` to a private, clean toolchain snapshot or pass `--snapshot NAME`. The snapshot needs Blood in `~/.local/bin`, the pinned TypeScript checkout at `~/reference/upstream`, `typescript@7.1.2`, `tsrs@7.1.0` and `tsc-rs@0.9.1` under `~/project/node_modules`, and an executable `~/verify-blood.sh` that checks the installation. Use a Linux x64 image with Node, a C compiler, Git and Python. Keep project checkouts out of the snapshot so each run starts with a fresh install.

```bash
python3 bench/projects/boat.py compare vitest t3code
python3 bench/projects/boat.py compare zod valibot arktype
python3 bench/projects/boat.py consumers
python3 bench/projects/boat.py exports
python3 bench/projects/boat.py checked-emit
python3 bench/projects/boat.py --ref HEAD bench
python3 bench/projects/boat.py check
```

The runner archives committed files only. Each machine records the Blood and Node versions, Linux release and kernel, CPU model and count, memory and stack limit in `run.log` before compilation. It checks the SHA-256 digest of the compressed archive on the machine before extraction. It logs Blood's source import and type check separately so a failure can be traced to the transfer, source store or compiler.

`compare` checks complete diagnostic text and first-party files for the ten timed projects and three additional correctness projects. `bench` measures only the original ten to preserve comparability. Both accept individual project names. The `check` command runs the release suite. The default per-process project timeout is 1,200 seconds.

Each invocation creates one machine with `--no-env --no-snapshots`. It saves the revision, sandbox ID, commands, log and available project results under `.cache/boat-*/`, then immediately deletes the disposable machine, including on failure or interruption. If deletion fails, the runner requests a stop, which also discards a machine created with `--no-snapshots`. The source snapshot or prepared sandbox stays available. A five-hour TTL limits abandoned runs if the client loses connectivity. Set `--ttl` in seconds for longer runs.

### Reuse installed dependencies

For repeated runs, you can fork a trusted, stopped Boat sandbox with the same toolchain and dependencies already installed under `~/project/bench/projects/inputs/<project>`. The runner creates a disposable fork on the default machine size. It checks each Git revision, requires an installed dependency directory, and rejects tracked edits and untracked files visible to Git except for the exact changes made by [configure.py](configure.py). It installs any missing checkout from its pin. Ignored files such as installed packages and generated declarations come from the trusted snapshot.

```bash
python3 bench/projects/boat.py --prepared-sandbox "$TSBL_PROJECT_SANDBOX" compare
python3 bench/projects/boat.py --prepared-sandbox "$TSBL_PROJECT_SANDBOX" bench
```

In January 2027 the date-fns lockfile referenced three JSR archives whose current registry URLs and SHA-512 digests differed from the pins. pnpm rejected a fresh install. Use a previously verified installation for this revision and keep the lockfile and package verification policies intact.

### Schema library correctness

[The three additional pins](correctness.json) include the packages' own type tests. Installations use each repository's frozen lockfile with lifecycle scripts disabled. The comparison fails if the type-test pattern finds no files or if TypeScript omits any of them. TSBL must list the same first-party paths and match all diagnostics, including nested explanations and duplicates. These checks do not execute the packages' runtime tests.

| Project | Entry point | First-party files | Required type test files | TypeScript 7.1.2 errors |
|---|---|---:|---:|---:|
| Zod | `packages/zod/tsconfig.test.json` | 338 | 198 | 0 |
| Valibot | `library/tsconfig.json` | 1,124 | 253 | 30 |
| ArkType | `tsconfig.json` | 1,093 | 124 | 0 |

Valibot's checked-in `moduleResolution: node` produces TS5108 in TypeScript 7. The scratch configuration selects `bundler` for both compilers. Its 30 reference errors occur in type assertions, including four TS2344 diagnostics in the `keyof` tests. A clean run on that package would miss those errors. Zod and ArkType use the checked-in configurations unchanged.

### Published packages

`consumers` checks small programs against the published declarations of [Zod](consumers/zod.ts), [Valibot](consumers/valibot.ts) and [ArkType](consumers/arktype.ts). Each program checks a schema with different input and output types, an optional array, and a library-specific operation. The Zod example also checks two recursive schemas, including optional and read-only properties several levels deep. The ArkType example checks that a branded Date retains its methods and rejects an unbranded value. Zod and ArkType each have seven deliberate errors. Valibot has four. The runner verifies that TypeScript reports exactly the codes marked on those lines before it compares full diagnostics with TSBL. Comments such as `// TS2322` do not suppress diagnostics.

These are strict NodeNext checks with `skipLibCheck`. They exercise applications that import the packages. Use `compare` for the upstream source suites. Both commands accept individual package names. For an existing local build, use the following commands from the repository root.

```bash
npm ci --prefix bench/projects/consumers --ignore-scripts --no-audit --no-fund
python3 bench/projects/compare.py --consumers --output .cache/consumers.json
```

### Declaration output from published packages

The `exports` command checks [valid examples](consumers/exports) that export inferred schemas. They exercise object selection and omission, optional and required fields, tuple inference, transformations, chained validation, numeric bounds, branded dates, and intersections that make an optional field required. This suite is separate from the negative examples above. It runs each package with strict NodeNext options twice, first with the default optional property rules and then with `--exactOptionalPropertyTypes`. Run it on Boat or with an existing build and the installation from the previous section.

```bash
python3 bench/projects/boat.py exports
python3 bench/projects/compare.py --exports --output .cache/exports.json
```

Each compiler has to exit cleanly and produce exactly one nonempty declaration file in a fresh directory. A project passes when the files match byte for byte in both modes. The JSON records SHA-256 digests and the position and text of any first difference separately under `strict` and `exact_optional`. Passing the diagnostic suite alone does not establish declaration compatibility.

### Declaration output from the schema repositories

On Boat, TSBL `6f4ef28` and TypeScript 7.1.2 emitted [2,551 identical
declaration files](declarations.json) across ArkType (1,089), Valibot
(1,124) and Zod (338). The two output trees had the same paths in each
project. The Linux binary built with Blood 0.0.28 had SHA-256
`b809f5e2dd77e1dcc6d0f2b857a503dd4dd837b20f4c985e79cdc4236fc0fccf`.

Run this check on the three pinned source trees after setup. It also accepts
individual project names, such as `zod` or `arktype`.

```bash
python3 bench/projects/boat.py declarations
python3 bench/projects/compare.py --project-declarations --output .cache/project-declarations.json
```

Both compilers emit into separate temporary directories with `--noCheck`,
`--noEmit false`, `--declaration` and `--emitDeclarationOnly`. The source root
is the repository root for ArkType and Zod and `library/src` for Valibot.
Setting it explicitly keeps the Zod files outside the config directory in
the comparison. The check fails if either compiler reports a diagnostic,
emits no declarations or writes an unexpected file. Every relative path
and every byte must match. The JSON lists missing, extra and changed files
and gives the first differing line, byte offset and hashes for each changed
file. Run `compare` separately to check type errors and source coverage.

### Complete output from the schema repositories

On Boat, TSBL `9fb3373` and TypeScript 7.1.2 emitted [10,205 identical
files](emit.json). The comparison covered 2,551 JavaScript files, 2,551
declarations, source maps for every file of both kinds and one JSON
file. ArkType accounted for 4,357 files, Valibot for 4,496 and Zod for
1,352. The release binary built with Blood 0.0.28 had SHA-256
`b74d1c0e62cea71fd0ecce266cfa82e4e136e7beabe3e086cd2de45afe254452`.

The same binary matched [18 diagnostics](consumers.json) from the
published package examples and [all six declaration comparisons](exports.json)
under strict checking with and without exact optional property types.

```bash
python3 bench/projects/boat.py --prepared-sandbox "$PREPARED_ID" --ref 9fb3373 --timeout 1650 emit
python3 bench/projects/compare.py --project-emit --output .cache/project-emit.json
```

This runs the same byte comparison with JavaScript, declarations and
both kinds of source map enabled. It also checks emitted JSON. Each
compiler must produce all four required kinds of output. For Valibot,
both commands enable `--rewriteRelativeImportExtensions` so that
`allowImportingTsExtensions` works with JavaScript output. These runs
use `--noCheck` and measure emit compatibility separately from type checking.

### Emit with type checking enabled

TSBL `12a1e78` and TypeScript 7.1.2 produced [10,205 byte-identical
files](checked-emit.json) on Boat with type checking enabled. Both
reported the same 30 diagnostics for Valibot and none for ArkType or
Zod. The Blood 0.0.28 release binary had SHA-256
`4e9de6565040481a4170a80690f7c891fed4b996845958036bfdfc8b69b5d78a`.

The `checked-emit` suite collects files and diagnostics from the same
compiler invocation. It explicitly sets `--noCheck false` for both
compilers. Every output byte and complete diagnostic must match, including
duplicate messages and continuation lines. A nonzero exit is valid only
when the compiler reports diagnostics and returns status 2. This covers
Valibot's expected errors while still requiring output from both compilers.

```bash
python3 bench/projects/boat.py --prepared-sandbox "$PREPARED_ID" --ref 12a1e78 --timeout 1650 checked-emit
python3 bench/projects/compare.py --project-checked-emit --output .cache/checked-emit.json
```

## Reproduce

The recorded run used a fork of the same prepared sandbox as the diagnostic comparison. The fork stopped after the runner downloaded the raw results.

```bash
python3 bench/projects/boat.py --prepared-sandbox "$PREPARED_ID" --ref 9b70c42 --timeout 1450 bench \
  t3code vitest playwright typeorm trpc excalidraw drizzle-orm date-fns xstate vscode
```

For a fresh installation, use a disposable Boat machine. The run used Ubuntu 24.04 x86-64, four AMD EPYC vCPUs and 8 GiB RAM. Prepare Git, Python 3, a C compiler, Node 24.22.1, npm and Blood 0.0.28. Start at the repository root with the full Git history available. Build before installing dependencies so Blood only sees the compiler sources.

```bash
scratch=$(mktemp -d)
mkdir "$scratch/compiler"
revision=9b70c42bb07e8978add50dd730fef675fd3ed4fc
git archive "$revision" package.blood src | tar -xf - -C "$scratch/compiler"
git archive "$revision" bench/measure.c bench/projects/{setup.py,pins.py,repos.json,correctness.json,configure.py,run.py} | tar -xf - -C "$scratch"
git archive HEAD bench/projects/{report.py,results.meta.json} | tar -xf - -C "$scratch"
cd "$scratch/compiler"
blood load --stage-only . --json
blood check --json
blood build --release -o tsbl
cp tsbl ..
cd ..
npm install --ignore-scripts typescript@7.1.2 tsrs@7.1.0 tsc-rs@0.9.1
cc -O2 -Wall -o bench/measure bench/measure.c
cd bench/projects
projects=(t3code vitest playwright typeorm trpc excalidraw drizzle-orm date-fns xstate vscode)
python3 setup.py "${projects[@]}"
python3 configure.py "${projects[@]}"
python3 run.py --timeout 1450 --output results.json
python3 report.py
```

Fresh installs require the original package archives to remain available with their pinned integrity values. See [Reuse installed dependencies](#reuse-installed-dependencies) if installation fails. Setup installs the pinned lockfiles with lifecycle scripts disabled. It generates Playwright's injected sources, builds three prerequisite date-fns packages and supplies VS Code's Electron typings. The configuration step applies TypeScript 7 compatibility settings in the temporary clones. The benchmark includes projects with reference errors, particularly XState where workspace imports are unresolved. Inspect warm-up logs before comparing different setups.

## Compare complete diagnostics locally

After preparing the pinned checkouts, run the correctness check separately from timing. From the repository root, use the reference CLI installed for the release checks and a freshly built Blood executable.

```bash
blood build --release -o .cache/tsbl
python3 bench/projects/compare.py --output .cache/projects.json
python3 bench/projects/compare.py --output .cache/subset.json t3code vitest
```

The check uses the projects in [repos.json](repos.json) and [correctness.json](correctness.json) and looks for their checkouts under `bench/projects/inputs`. Repeat `--inputs PATH` to search other prepared directories. Use `--tsc PATH`, `--tsbl PATH` and `--timeout SECONDS` to override the binaries and the per-process time limit.

A project passes when both processes finish with valid exit codes, list the same first-party paths and report identical diagnostics, including locations, messages, indented explanations and duplicate counts. The check ignores differences in diagnostic order and line endings. The JSON file records missing and extra diagnostics and paths after each project. A timeout, crash, configuration failure, unexpected output or difference fails the command. Matching headers are reported separately for comparison with the Boat samples.

The check covers the selected projects in `--noEmit` mode. It does not compare the contents of dependency declarations, editor results or emitted files.
