# Boat measurements · 2026-12-27

[Results](report.html) · [Raw samples](results.json) · [Repository pins](repos.json)

We ranked public repositories classified by GitHub as TypeScript by repository size in KiB. GitHub search returned 26 results above 30,000,000 KiB with no truncation. This ranking includes history and assets and does not rank by TypeScript lines or stars. The ten pinned trees contain 2,069 regular TypeScript-family files totaling 50,360,010 bytes.

The default Boat machine ran Ubuntu 24.04 x86-64 on four AMD EPYC vCPUs with 8 GB RAM. Each command read all tracked .ts, .tsx, .mts and .cts files including declarations in sorted order. No dependency installs or build scripts from the sampled projects were run. TypeScript 7.1.2, [Oxc tsrs](https://github.com/oxc-project/tsrs) 7.1.0 and [pingdotgg tsc-rs](https://github.com/pingdotgg/ts-rust) 0.9.1 ran as native binaries. Oxc pins the same TypeScript commit as the reference. The pingdotgg binary reports 7.2.0-dev.20261208.1, so some differences may be version-specific. All three used `--noEmit --ignoreConfig --pretty false --noResolve --skipLibCheck --jsx preserve`. TSBL used `--noEmit --noResolve --skipLibCheck --jsx preserve` and checked all explicit inputs in one program. All four reported diagnostics on every repository. TSBL omits checks and can report spurious errors, so these figures do not establish equivalent performance.

Each executable had one warm-up followed by eight measured runs. A balanced Latin square and its reverse put each executable twice in every position and twice after each other executable within rounds. The Linux helper measures monotonic elapsed time, total child CPU time (user plus system across threads) and peak RSS. Output was captured in a temporary file. The report uses per-repository medians. The summary adds those medians for elapsed time, CPU time and errors, and takes the maximum median RSS. Shared counts matching first lines of errors against TypeScript during warm-up, including file, position, code and message. Duplicate lines count up to their frequency in both outputs. This excludes continuation lines and does not establish full parity. CPU time can exceed elapsed time. The measured build includes the whole-program JavaScript emitter, directory import normalization, enum checking and the generated library index. It includes the checker split, typed nodes and symbols, namespace merging and iteration checks. It predates the expanded Map and Set checks. The reverse delta in measured.patch reconstructs that source in a disposable copy.

## Reproduction on a fresh Boat Linux machine

Install Blood 0.0.25 outside the source directory, along with Python 3, Git, a C compiler and npm. Start at the repository root with the full Git history available. To refresh repository selection separately, use `python3 bench/rank.py` with an authenticated GitHub CLI and inspect the new pins.

```sh
scratch=$(mktemp -d)
git archive f3ace5b8fe420e7225c777d5ba1f254f806882cb package.blood src bench | tar -xf - -C "$scratch"
cd "$scratch"
git apply --whitespace=nowarn bench/measured.patch
blood load .
blood build --release -o tsbl
npm install --ignore-scripts typescript@7.1.2 tsrs@7.1.0 tsc-rs@0.9.1
cd bench
python3 fetch.py
cc -O2 -Wall -o measure measure.c
python3 run.py
python3 report.py
```
