"""How docs/validation/2026-12-16-mined-set-proposal.md was searched. Walk each project's commits newest first (GitHub API, read only) and keep small bug fixes with a test.

    python tools/mine_fixes.py candidates.json [projects.json [since, YYYY-MM-DD]]     projects: [["owner/repo", "src/pkg"], ...]"""
import json, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
P = [("marshmallow-code/marshmallow","src/marshmallow"),("pallets/werkzeug","src/werkzeug"),("pallets/jinja","src/jinja2"),
 ("pallets/click","src/click"),("pallets-eco/wtforms","src/wtforms"),("andialbrecht/sqlparse","sqlparse"),("pypa/packaging","src/packaging"),
 ("python-poetry/tomlkit","tomlkit"),("python-babel/babel","babel"),("collective/icalendar","src/icalendar"),("networkx/networkx","networkx"),
 ("python-attrs/cattrs","src/cattrs"),("python-humanize/humanize","src/humanize"),("Python-Markdown/markdown","markdown"),
 ("PyCQA/isort","isort"),("davidhalter/parso","parso"),("hgrecco/pint","pint"),("marshmallow-code/apispec","src/apispec")]
if len(sys.argv) > 2: P = [tuple(p) for p in json.load(open(sys.argv[2]))]
SINCE = sys.argv[3] if len(sys.argv) > 3 else "2023-01-01"
FIX = re.compile(r"\b(fix(e[sd])?|bug|regression|crash|incorrect|wrong)\b", re.I)
NO = re.compile(r"\b(typo|docs?|docstring|typing|mypy|pyright|lint|ci|flak[ey]|type hints?|annotations?|deprecat\w*|bump|release|changelog)\b", re.I)
def api(path):
    r = subprocess.run(["gh","api",path],capture_output=True,text=True)
    return json.loads(r.stdout) if r.returncode == 0 else None
def test(f): return bool(re.search(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*\.py$|_test\.py$", f))
def walk(p):
    repo, src = p; meta = api(f"repos/{repo}"); kept=[]; seen=0; rej={}
    for page in (1,2,3):
        cs = api(f"repos/{repo}/commits?path={src}&since={SINCE}T00:00:00Z&until=2026-12-17T00:00:00Z&per_page=100&page={page}") or []
        for c in cs:
            seen += 1
            def no(w): rej[w]=rej.get(w,0)+1
            head = c["commit"]["message"].split("\n")[0]
            if len(c["parents"]) != 1: no("merge"); continue
            if not FIX.search(c["commit"]["message"]): no("message"); continue
            if NO.search(head): no("message says docs/typing/ci"); continue
            d = api(f"repos/{repo}/commits/{c['sha']}")
            if not d: no("api"); continue
            fs = d["files"]; s=[f for f in fs if f["filename"].endswith(".py") and f["filename"].startswith(src+"/") and not test(f["filename"])]
            t=[f for f in fs if test(f["filename"]) and f["additions"]]
            if not t: no("no test added"); continue
            if not 1<=len(s)<=2 or any(f["status"]!="modified" for f in s): no("source files not 1-2 modified"); continue
            if sum(f["changes"] for f in s)>40: no("over 40 source lines"); continue
            kept.append(dict(repo=repo,fixed=c["sha"],buggy=c["parents"][0]["sha"],date=c["commit"]["committer"]["date"][:10],subject=head,
              body=c["commit"]["message"][:600],src=[(f["filename"],f.get("patch","")) for f in s],tests=[(f["filename"],f.get("patch","")) for f in t]))
            if len(kept)>=6: break
        if len(kept)>=6 or len(cs)<100: break
    return dict(repo=repo,license=((meta or {}).get("license") or {}).get("spdx_id"),size_kb=(meta or {}).get("size"),src=src,seen=seen,rejected=rej,kept=kept)
with ThreadPoolExecutor(6) as ex: out=list(ex.map(walk,P))
json.dump(out,open(sys.argv[1],"w"),indent=1)
for r in out:
    print("##",r["repo"],r["license"],r["size_kb"],"KB seen",r["seen"],r["rejected"])
    for k in r["kept"]: print("  ",k["fixed"][:9],k["date"],k["subject"][:80],[(f,len(x.splitlines())) for f,x in k["src"]])
