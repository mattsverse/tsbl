"""Pin GitHub's largest public TypeScript repositories by reported repository size."""
import json,subprocess,concurrent.futures
def api(path):
    return json.loads(subprocess.check_output(['gh','api',path]))
def pin(repo):
    name=repo['full_name']
    sha=api(f"repos/{name}/commits/{repo['default_branch']}")['sha']
    return dict(name=name,sha=sha,size_kib=repo['size'])
data=api('search/repositories?q=language:TypeScript+size:>30000000+is:public&per_page=100')
assert not data['incomplete_results'] and len(data['items'])==data['total_count']>=10
with concurrent.futures.ThreadPoolExecutor(5) as pool:
    print(json.dumps(list(pool.map(pin,sorted(data['items'],key=lambda x:-x['size'])[:10])),indent=2))
