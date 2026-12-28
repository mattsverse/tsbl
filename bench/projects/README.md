# Project type checks on Boat

[Chart](report.html) · [Raw samples](results.json) · [Revisions and entry points](repos.json) · [Earlier GitHub size ranking](../README.md)

This suite checks one project per checkout with its dependencies installed. [Microsoft's native port announcement](https://devblogs.microsoft.com/typescript/typescript-native-port/) includes VS Code, Playwright and TypeORM. We took those three plus T3 Code, Drizzle ORM, date-fns and XState from [Oxc's tsrs project list](https://github.com/oxc-project/tsrs/blob/4e41eb73ea829ccc69af899fa52b660dc48e3ae6/bench/projects.json). The tRPC and Excalidraw pins come from [pingdotgg's benchmark apps](https://github.com/pingdotgg/ts-rust/tree/8ff1f8db21d4bd6d0aea28e3b28da1c7883b3fe5/scripts/bench-apps). Vitest's core package is an additional workload. Our machine, software versions and setup differ from published runs.

## How to read the chart

Each command runs from the repository root with `--noEmit -p <config>`. The three reference binaries also use `--pretty false`. There is one warm-up, then four fresh processes per compiler in balanced order. Each compiler appears once per position and once after each other compiler within rounds. Incremental projects use a fresh build-info file each time. TSBL has no persistent incremental state.

The Linux helper uses a monotonic clock and wait4. CPU time includes user and system time on all threads. Peak RSS is the high-water mark of resident memory for one process. The chart uses the median of each metric. A failed warm-up, including a signal or missing project, gets no timing bar. Its recorded high-water mark is only a lower bound on what a complete check might need.

The file counts come from TypeScript's `--listFilesOnly`. Project files exclude dependencies under node_modules and files outside the checkout. The other compilers can resolve different inputs. The error comparison counts identical first lines of errors including position, code and message, with multiplicity. It excludes continuations and warnings. Zero errors on two tools alone cannot establish equivalence. TSBL still misses checks and emits spurious errors, so speedup claims would be misleading.

## Results and limitations

Both Rust ports matched all 433 TypeScript error headers across the ten projects. On the first T3 Code run, pingdotgg's CLI also reported 31 Effect diagnostics. The recorded run disables the plugin in both the server config and its shared base for every compiler. No diagnostics were filtered out to achieve this match.

All four compilers completed the ten projects and listed the same 18,739 first-party paths across them. Their dependency lists differ. TSBL uses a generated library index and models only some standard library members. It matched 314 of TypeScript's 433 error headers and reported 37,612 errors in total. Every project had differences. The measured patch preserves the exact compiler sources for this run.

The ten project medians total 159.18 seconds of wall time and 159.14 seconds of CPU time for TSBL. VS Code accounted for 60.58 seconds of wall time and had the highest TSBL median peak RSS at 3,993 MiB. On T3 Code, TSBL matched five of six reference errors and reported 5,972 errors in total. On Vitest, it matched one of three and reported 719. These results measure an intermediate Blood build. Changes made after the run require fresh measurements.

## Reproduce

Use a fresh disposable Boat machine. The run used Ubuntu 24.04 x86-64, four AMD EPYC vCPUs and 8 GiB RAM. Prepare Git, Python 3, a C compiler, Node, npm and Blood 0.0.25. Start at the repository root with the full Git history available. The archive supplies the exact source revision the patch expects.

```sh
scratch=$(mktemp -d)
git archive f3ace5b8fe420e7225c777d5ba1f254f806882cb package.blood src bench | tar -xf - -C "$scratch"
cd "$scratch"
git apply --whitespace=nowarn bench/projects/measured.patch
blood load .
blood build --release -o tsbl
npm install --ignore-scripts typescript@7.1.2 tsrs@7.1.0 tsc-rs@0.9.1
cc -O2 -Wall -o bench/measure bench/measure.c
cd bench/projects
python3 setup.py
python3 configure.py
python3 run.py
python3 report.py
```

Setup installs the pinned lockfiles with lifecycle scripts disabled. It generates Playwright's injected sources, builds three prerequisite date-fns packages and supplies VS Code's Electron typings. The configuration step applies TypeScript 7 compatibility settings in the temporary clones. The benchmark includes projects with reference errors, particularly XState where workspace imports are unresolved. Inspect warm-up logs before comparing different setups.
