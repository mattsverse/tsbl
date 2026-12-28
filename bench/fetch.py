"""Fetch only source blobs. Keep untrusted repository code out of the benchmark driver."""
import concurrent.futures, json, pathlib, subprocess
def fetch(item):
    root=pathlib.Path("inputs", item['name'])
    root.mkdir(parents=True,exist_ok=True)
    def git(*args, **kw):
        return subprocess.check_output(['git',*args],cwd=root,**kw)
    git('init','-q')
    if not git('remote').strip():
        git('remote','add','origin','https://github.com/'+item['name']+'.git')
    git('fetch','-q','--filter=blob:none','--depth=1','origin',item['sha'])
    git('read-tree','FETCH_HEAD')
    files=[]
    blobs=set()
    for entry in git('ls-files','-s','-z').split(b'\0'):
        if entry.startswith(b'100'):
            path=entry.split(b'\t',1)[1]
            if path.endswith((b'.ts',b'.tsx',b'.mts',b'.cts')):
                files.append(path)
                blobs.add(entry.split()[1])
    if files:
        # Batch missing blobs in one fetch instead of one round trip per path.
        git('fetch','-q','--no-tags','--no-write-fetch-head','--recurse-submodules=no',
            '--filter=blob:none','--stdin','origin',input=b'\n'.join(sorted(blobs))+b'\n')
        git('checkout-index','-f','-z','--stdin',input=b'\0'.join(files)+b'\0')
    print(item['name'],len(files),flush=True)
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    list(pool.map(fetch,json.load(open('repos.json'))))
