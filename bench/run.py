"""Run from bench/ on a Linux Boat machine after fetch.py and a release build."""
import collections, json, os, pathlib, re, statistics, subprocess, tempfile

tsc = '../node_modules/@typescript/typescript-linux-x64/lib/tsc'
assert subprocess.check_output([tsc, '--version']).strip()==b'Version 7.1.2'
tsrs = '../node_modules/@tsrs/linux-x64-gnu/tsrs'
metadata=json.load(open('../node_modules/tsrs/package.json'))
assert metadata['version']=='7.1.0'
assert metadata['tsrs']['typescriptCommit']=='715a8bf8d11b6ffac48be74167ea8caefa09e7a7'
print(subprocess.check_output([tsrs, '--version'],text=True).strip(),flush=True)
ping = '../node_modules/@tsc-rs/linux-x64/lib/tsc'
assert json.load(open('../node_modules/tsc-rs/package.json'))['version']=='0.9.1'
assert subprocess.check_output([ping, '--version']).strip()==b'Version 7.2.0-dev.20261208.1'
commands = {'tsc':[tsc,'--noEmit','--ignoreConfig','--pretty','false','--noResolve','--skipLibCheck','--jsx','preserve'],
            'tsrs':[tsrs,'--noEmit','--ignoreConfig','--pretty','false','--noResolve','--skipLibCheck','--jsx','preserve'],
            'tsc-rs':[ping,'--noEmit','--ignoreConfig','--pretty','false','--noResolve','--skipLibCheck','--jsx','preserve'],
            'tsbl':['../tsbl','--noEmit','--noResolve','--skipLibCheck','--jsx','preserve']}
def measure(args, diagnostics=None):
    with tempfile.TemporaryFile() as output:
        child=subprocess.run(['./measure',*args],stdout=output,stderr=subprocess.PIPE,timeout=180)
        wall,cpu,rss=child.stderr.split()
        output.seek(0)
        data=output.read()
        errors=re.findall(rb'error TS(\d+):',data)
        if diagnostics is not None:
            # Compare the first line including the file, position, code and
            # message. A multiset preserves duplicates and ignores output order.
            diagnostics.update(line for line in data.splitlines() if re.search(rb'error TS\d+:',line))
        if child.returncode not in (0,1,2) or (child.returncode and not errors):
            raise RuntimeError((args[0],child.returncode,data[:400]))
        return dict(wall_ms=float(wall),cpu_ms=float(cpu),
                    rss_kib=int(rss),exit=child.returncode,errors=len(errors))
results=[]
for item in json.load(open('repos.json')):
    root=pathlib.Path('inputs',item['name'])
    files=sorted(str(p) for p in root.rglob('*') if p.suffix in ('.ts','.tsx','.cts','.mts') and p.is_file())
    assert files,item
    runs={key:[] for key in commands}
    diagnostics={key:collections.Counter() for key in commands}
    for key,cmd in commands.items():
        measure(cmd+files, diagnostics[key])
    shared={key:sum((counter & diagnostics['tsc']).values()) for key,counter in diagnostics.items()}
    # Balanced Latin square, then reverse all four rows. Each tool runs twice
    # per position and follows each other tool twice within measured rounds.
    names = list(commands)
    orders = [[names[(i+j)%4] for j in (0,1,3,2)] for i in range(4)]
    for order in orders + [row[::-1] for row in reversed(orders)]:
        for key in order:
            runs[key].append(measure(commands[key]+files))
    medians={k:{m:statistics.median(r[m] for r in rows) for m in rows[0]} for k,rows in runs.items()}
    row=dict(**item,files=len(files),bytes=sum(os.stat(p).st_size for p in files),medians=medians,runs=runs,shared_error_headers=shared)
    print(item['name'],medians,flush=True)
    results.append(row)
    pathlib.Path('results.json').write_text(json.dumps(results,indent=2)+'\n')
