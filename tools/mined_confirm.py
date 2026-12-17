"""Confirm each mined bug: the project's own tests on the fix, and on the fix's tree with the bug's files put back."""
import json, os, subprocess, sys
import xml.etree.ElementTree as ET
from pathlib import Path
R=Path(__file__).resolve().parent.parent; sys.path.insert(0,str(R/'tools'))
import validate as v
W=Path.home()/'lg-validation'; OUT=W/'mined'; ENVS=OUT/'envs'; WT=OUT/'wt'
CASES=json.load(open(R/'tools/validation/mined-proposal.json'))
ENVS.mkdir(exist_ok=True); WT.mkdir(exist_ok=True)
DEPS={'marshmallow':['simplejson'],'werkzeug':['markupsafe','ephemeral-port-reserve','cffi','cryptography','pytest-timeout','watchdog'],'click':[],'wtforms':['markupsafe','babel','email-validator'],
 'sqlparse':[],'packaging':['pretend','hypothesis','tomli_w'],'tomlkit':['PyYAML'],'babel':['freezegun','pytz','jinja2','setuptools'],
 'icalendar':['python-dateutil','typing-extensions','tzdata','hypothesis','pytz'],'networkx':[],'cattrs':['attrs','typing-extensions','hypothesis','pytest-benchmark','immutables'],
 'humanize':['freezegun'],'markdown':['pyyaml'],'isort':['mypy-extensions','hypothesis','colorama'],'apispec':['packaging','marshmallow','openapi-spec-validator','pyyaml']}
def sh(*a,**k): return subprocess.run(a,capture_output=True,text=True,**k)
def env_for(n):
    e=ENVS/n; py=e/'bin/python'
    if not (e/'ok').exists():
        r=sh('uv','venv','-q','--python','3.12',str(e)); assert not r.returncode,r.stderr
        r=sh('uv','pip','install','-q','--only-binary',':all:','--python',str(py),'pytest','pytest-benchmark',*DEPS[n]); assert not r.returncode,r.stderr
        if n in('isort','networkx','markdown'):
            c=W/'repos'/v._slug('https://github.com/'+next(x['repo'] for x in CASES if x['repo'].endswith('/'+n)))
            r=sh('uv','pip','install','-q','--no-deps','--python',str(py),'-e',str(c)); assert not r.returncode,r.stderr
        (e/'ok').write_text('')
    return py
def junit(py,wt,tests,tag):
    x=OUT/'junit'/f'{tag}.xml'; x.parent.mkdir(exist_ok=True); x.unlink(missing_ok=True)
    env={k:val for k,val in os.environ.items() if k not in('PYTHONPATH','PYTHONHOME')}
    env['PYTHONPATH']=os.pathsep.join([str(wt/'src'),str(wt)]); env['PYTHONDONTWRITEBYTECODE']='1'
    r=sh(str(py),'-m','pytest','-q','-q','--tb=line','-p','no:cacheprovider',f'--junitxml={x}',*tests,cwd=wt,env=env,timeout=600)
    res={}
    if x.exists():
        for c in ET.parse(x).iter('testcase'):
            bad=[t.tag for t in c if t.tag in('failure','error','skipped')]
            res[c.get('classname','')+'::'+c.get('name','')]=bad[0] if bad else 'passed'
    return res,(r.stdout+r.stderr)[-700:]
cases=json.load(open(R/'tools/validation/mined-proposal.json')); only=sys.argv[1:]; rows=[]
for i,c in enumerate(cases,1):
    n=c['repo'].split('/')[1]; tag=f"{n}-{c['fixed'][:7]}"
    if only and n not in only and str(i) not in only: continue
    py=env_for(n); clone=W/'repos'/v._slug('https://github.com/'+c['repo']); wt=WT/tag
    keep=n=='babel' and (wt/'babel/global.dat').exists()
    if keep: sh('git','-C',str(wt),'checkout','-f',c['fixed'],'--','.')
    elif wt.exists(): sh('git','-C',str(clone),'worktree','remove','--force',str(wt))
    if not keep:
      r=sh('git','-C',str(clone),'worktree','add','-q','--detach',str(wt),c['fixed']); assert not r.returncode,r.stderr
    if n=='humanize': (wt/'src/humanize/_version.py').write_text("__version__ = version = '0.0.0'\n__version_tuple__ = version_tuple = (0, 0, 0)\n")
    if n=='icalendar': (wt/'src/icalendar/_version.py').write_text("__version__ = version = '0.0.0'\n__version_tuple__ = version_tuple = (0, 0, 0)\n")
    if n=='babel' and not keep: 
        r=sh(str(py),'scripts/download_import_cldr.py',cwd=wt,env={**os.environ,'PYTHONPATH':str(wt)}); print(' cldr',r.returncode,(r.stdout+r.stderr)[-200:].replace('\n',' '))
    tests=[t for t in c['tests'] if t.endswith('.py') and Path(t).name.startswith('test_') and t!='tests/test_toml_tests.py']
    good,g_out=junit(py,wt,tests,tag+'-fixed')
    for f in c['files']:
        (wt/f).write_bytes(subprocess.run(['git','-C',str(clone),'show',f"{c['buggy']}:{f}"],capture_output=True,check=True).stdout)
    bad,b_out=junit(py,wt,tests,tag+'-buggy')
    f2p=[t for t,s in good.items() if s=='passed' and bad.get(t) in('failure','error')]
    rows.append({'n':i,'case':tag,'passed_fixed':sum(s=='passed' for s in good.values()),'failed_fixed':sum(s in('failure','error') for s in good.values()),'f2p':f2p,'lost':len(set(good)-set(bad))})
    print(i,tag,'fixed pass',rows[-1]['passed_fixed'],'fixed fail',rows[-1]['failed_fixed'],'F2P',len(f2p),f2p[:2],'' if f2p else '\n   '+g_out[-400:]+'\n   '+b_out[-300:],flush=True)
p=OUT/'confirm.json'; old={r['case']:r for r in json.load(open(p))} if p.exists() else {}
old.update({r['case']:r for r in rows}); p.write_text(json.dumps(list(old.values()),indent=1))
