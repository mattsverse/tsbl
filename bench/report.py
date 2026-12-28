"""Generate a self-contained HTML report from the raw Boat samples."""
import html,json
from pathlib import Path
base=Path(__file__).parent
rows=json.loads((base/'results.json').read_text())
assert len(rows)==10
doc="""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TSBL on Boat</title><style>
body{font:14px/1.45 system-ui;color:var(--foreground,#202529);margin:12px}
h2{font-size:19px;margin:0}p{margin:6px 0 12px}
table{min-width:655px;width:100%;border-collapse:collapse;font-size:12px;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:5px;border-bottom:1px solid #8884}
th:first-child{text-align:left;overflow-wrap:anywhere;width:29%}
td{min-width:67px}small{font-weight:400;opacity:.8}
span{display:block;position:relative;padding-right:3px}
span:before{content:'';position:absolute;inset:2px auto 2px 0;width:var(--w);background:var(--c);opacity:.25}
i{display:inline-block;width:10px;height:10px;margin-right:4px}
div{overflow:auto}
</style><body><h2>Boat · TypeScript source checks</h2>
<p>TSBL implements a subset. The diagnostic totals show the gap in coverage. These timings cannot establish a compiler speedup.</p>
<p><i style="background:#4285db"></i>TypeScript 7.1.2 &nbsp; <i style="background:#d78124"></i>Oxc tsrs 7.1.0 &nbsp; <i style="background:#ac66cc"></i>pingdotgg tsc-rs 0.9.1 &nbsp; <i style="background:#0fa478"></i>TSBL</p>
<div><table><thead><tr><th>Repository</th><th>Wall ms</th><th>CPU ms</th><th>Peak MiB</th><th>Errors</th><th>Shared</th></tr></thead><tbody>"""
totals={key:{metric:(max if metric=='rss_kib' else sum)(row['medians'][key][metric] for row in rows)
             for metric in ('wall_ms','cpu_ms','rss_kib','errors')} for key in rows[0]['medians']}
summary=dict(name='Total · highest peak RSS',files=sum(r['files'] for r in rows),bytes=sum(r['bytes'] for r in rows),medians=totals)
keys=('tsc','tsrs','tsc-rs','tsbl')
labels=('TypeScript','tsrs','tsc-rs','TSBL')
summary['shared_error_headers']={k:sum(r['shared_error_headers'][k] for r in rows) for k in keys}
for row in [summary,*rows]:
    doc+=f'<tr><th>{html.escape(row["name"])}<br><small>{row["files"]:,} files · {row["bytes"]/2**20:.2f} MiB</small></th>'
    for metric in ['wall_ms','cpu_ms','rss_kib','errors','shared']:
        values=[row['shared_error_headers'][k] if metric=='shared' else row['medians'][k][metric]/(1024 if metric=='rss_kib' else 1) for k in keys]
        doc+='<td>'
        for name,v,c in zip(labels,values,['#4285db','#d78124','#ac66cc','#0fa478']):
            width=100*v/max(max(values),.001)
            label=f'{v:,.0f}' if metric in ('errors','shared') else f'{v:,.1f}'
            doc+=f'<span title="{name} · {label}" aria-label="{name} {label}" style="--w:{width:.1f}%;--c:{c}">{label}</span>'
        doc+='</td>'
    doc+='</tr>'
doc+='''</tbody></table></div><p><small>Shared counts first lines of errors also reported by TypeScript, including file, position, code and message. Bars scale within each repository and metric. Medians of eight measured runs per executable after warm-up. Oxc targets TypeScript 7.1.2. The pingdotgg release reports 7.2.0-dev.20261208.1. Linux x64 · 4 vCPUs · 8 GB. CPU sums user and system time across threads. Dependency installation and project configuration excluded.</small></p></body></html>'''
(base/'report.html').write_text(doc)
