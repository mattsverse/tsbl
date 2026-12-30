"""Render the pinned project measurements. Never rank unsuccessful runs."""

import hashlib
import html
import json
from pathlib import Path
from statistics import median

BASE = Path(__file__).resolve().parent
TOOLS = {
    "tsc": "TypeScript",
    "tsrs": "Oxc tsrs",
    "tsc-rs": "pingdotgg tsc-rs",
    "tsbl": "Blood TSBL",
}
METRICS = {
    "wall_ms": "Wall time · ms",
    "cpu_ms": "CPU time · ms",
    "rss_kib": "Peak RSS · MiB",
}
COLORS = ("var(--chart-1,#4384cf)", "var(--chart-2,#a67713)", "var(--chart-3,#9369bb)", "var(--chart-4,#009977)")
SAMPLES = (BASE / "results.json").read_bytes()
META = json.loads((BASE / "results.meta.json").read_text())
PUBLISHED = hashlib.sha256(SAMPLES).hexdigest() == META["results_sha256"]
REVISION = f"TSBL revision {html.escape(META['revision'][:7])}." if PUBLISHED else "Local run."
ROWS = json.loads(SAMPLES)
PINS = json.loads((BASE / "repos.json").read_text())
assert len(ROWS) == len(PINS)
for row, pin in zip(ROWS, PINS):
    assert all(row[k] == v for k, v in pin.items())
    for key in TOOLS:
        samples = row["runs"][key]
        if "failure" in row["preflight"][key]:
            assert not samples and key not in row["medians"]
            continue
        assert len(samples) == 4
        assert all(
            (sample["exit"], sample["errors"]) == (row["preflight"][key]["exit"], row["preflight"][key]["errors"])
            for sample in samples
        )
        assert row["shared_error_headers"][key] <= min(row["preflight"][key]["errors"], row["preflight"]["tsc"]["errors"])
        for metric in METRICS:
            assert median(r[metric] for r in samples) == row["medians"][key][metric]

def summary():
    complete = [row for row in ROWS if all(key in row["medians"] for key in TOOLS)]
    if not complete:
        return "<p>No project completed on every compiler.</p>"
    ranks = []
    for key in TOOLS:
        medians = [row["medians"][key] for row in complete]
        ranks.append((
            sum(m["wall_ms"] for m in medians) / 1000,
            sum(m["cpu_ms"] for m in medians) / 1000,
            max(m["rss_kib"] for m in medians) / 1024,
            sum(row["preflight"][key]["errors"] for row in complete),
            sum(row["shared_error_headers"][key] for row in complete),
        ))
    title = f"{len(complete)} of {len(ROWS)} projects completed by all four compilers"
    text = f'<h2>{title}</h2><p>Wall and CPU times sum project medians. Memory shows the highest project median. Error counts come from warm-ups.</p>'
    text += '<div><table><thead><tr><th>Compiler</th><th>Wall · s</th><th>CPU · s</th><th>Peak RSS · MiB</th><th>Errors</th><th>Matched</th></tr></thead><tbody>'
    for key, values in zip(TOOLS, ranks):
        color = COLORS[list(TOOLS).index(key)]
        text += f'<tr><th scope="row"><i style="background:{color}"></i>{TOOLS[key]}</th>'
        for i, value in enumerate(values[:3]):
            width = 100 * value / max(row[i] for row in ranks)
            text += f'<td><span style="--c:{color};--w:{width:.2f}%">{value:,.1f}</span></td>'
        text += f'<td>{values[3]:,}</td><td>{values[4]:,}</td></tr>'
    return text + '</tbody></table></div><h2>Individual projects</h2>'


doc = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TypeScript project checks on Boat</title>
<style>
*{box-sizing:border-box}body{font:14px/1.45 var(--font-sans,system-ui);color:var(--foreground,#242831);margin:0}
h2{font-size:16px;margin:18px 0 4px}h1{font-size:21px;letter-spacing:-.4px;margin:0}p{margin:6px 0 14px;max-width:90ch}
table{width:100%;min-width:700px;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:12px}
th,td{text-align:right;padding:3px 4px}th:first-child{text-align:left}
thead th,tr.first>*{border-top:1px solid var(--border,#8885)}th[scope=rowgroup]{width:17%;vertical-align:top;padding-top:7px}
th[scope=row]{text-align:left;font-weight:500;white-space:nowrap}td.metric{width:15%}
a{color:inherit}small{font-weight:400;opacity:.8}i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:5px}
span{display:block;position:relative;padding-right:3px}
span:before{content:'';position:absolute;inset:1px auto 1px 0;width:var(--w);background:var(--c);opacity:.24}
div{overflow:auto}td.failed{text-align:left;color:var(--warning,#c46732)}td.diff{font-weight:700}
</style><body><h1>TypeScript project checks on Boat</h1>
<p>Four native compilers, one project per repository. """ + REVISION + """ Each bar shows a median of four runs. Compare bars within the same project and metric. Different diagnostics indicate different work.</p>""" + summary() + """
<div><table><thead><tr><th>Project</th><th>Compiler</th><th>Shared files</th>"""
doc += "".join(f"<th>{m}</th>" for m in METRICS.values())
doc += "<th>Errors</th><th>Matched</th></tr></thead><tbody>"
for row in ROWS:
    name = html.escape(row["name"])
    url = f"https://github.com/{name}/blob/{row['sha']}/{row['config']}"
    doc += f'<tr class="first"><th scope="rowgroup" rowspan="4"><a href="{url}">{name.split("/")[-1]}</a><br><small>{row["files"]:,} project files<br>{row["program_files"]:,} total</small></th>'
    for i, (key, title) in enumerate(TOOLS.items()):
        if i:
            doc += "<tr>"
        color = COLORS[i]
        doc += f'<th scope="row"><i style="background:{color}"></i>{title}</th>'
        coverage = row["coverage"][key]
        label = "—" if coverage.get("unavailable") else f"{coverage['shared']:,}"
        if coverage.get("extra"):
            label += f" +{coverage['extra']:,}"
        doc += f"<td>{label}</td>"
        probe = row["preflight"][key]
        if "failure" in probe:
            reason = html.escape(probe["failure"])
            peak = (
                f" · {probe['rss_kib'] / 1024:,.0f} MiB peak before termination"
                if "rss_kib" in probe
                else ""
            )
            doc += f'<td class="failed" colspan="5">Did not finish · {reason}{peak}</td></tr>'
            continue
        for key_metric in METRICS:
            value = row["medians"][key][key_metric]
            width = 100 * value / max(m[key_metric] for m in row["medians"].values())
            display = value / 1024 if key_metric == "rss_kib" else value
            doc += f'<td class="metric"><span style="--c:{color};--w:{width:.2f}%">{display:,.1f}</span></td>'
        errors, shared = probe["errors"], row["shared_error_headers"][key]
        cls = (
            "diff"
            if errors != shared or shared != row["preflight"]["tsc"]["errors"]
            else ""
        )
        doc += f'<td class="{cls}">{errors:,}</td><td>{shared:,}</td></tr>'
doc += "</tbody></table></div>\n<p><small>"
if PUBLISHED:
    doc += html.escape(
        f"{META['platform']} · {META['vcpus']} {META['cpu']} vCPUs · {META['memory_gib']} GiB RAM. "
        f"TypeScript {META['typescript']}, tsrs {META['tsrs']}, tsc-rs {META['tsc-rs']} "
        f"and TSBL built with Blood {META['blood']}. Each process had a {META['timeout_s']:,}-second limit. "
    )
doc += """CPU adds user and system time across threads. Shared files counts matching project paths, plus extras. A dash means no usable listing. Matched counts matching error headers during warm-up. File counts come from TypeScript. Terminated runs have no timing bars.</small></p></body></html>"""
(BASE / "report.html").write_text(doc)
