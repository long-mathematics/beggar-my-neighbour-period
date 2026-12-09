#!/usr/bin/env python3
# Copyright (c) 2026 Christopher D. Long. SPDX-License-Identifier: MIT
"""Measured, reproducible standalone/bundled SAT and standalone SMT execution.

Copied byte-for-byte into the BMN project. No installation or PATH mutation.
CNF SAT models are checked clause by clause; applications must also replay
mathematical witnesses. Proof eligibility requires an independent checker.
"""
from __future__ import annotations
import argparse,hashlib,importlib.metadata,json,os,re,signal,subprocess,sys,time
from pathlib import Path

DEFAULT_PATHS={'cadical':'/opt/cadical-3.0.1/bin/cadical','kissat':'/opt/kissat-4.0.4/bin/kissat',
 'drat_trim':'/opt/drat-trim/bin/drat-trim','lrat_check':'/opt/drat-trim/bin/lrat-check',
 'bitwuzla':'/opt/bitwuzla-0.11.0/bin/bitwuzla'}
BACKENDS=('cadical300','kissat404','cadical-native','kissat-native')

def sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write(path,obj):Path(path).write_text(json.dumps(obj,indent=2)+'\n')
def add_arguments(parser):
 parser.add_argument('--solver-config',type=Path,help='JSON executable-path overrides; each path must be absolute')
 for key in DEFAULT_PATHS:parser.add_argument('--'+key.replace('_','-'),dest=key,default=None)
 parser.add_argument('--seed',type=int,default=0)
 parser.add_argument('--proof-format',choices=('drat','lrat'),default='drat')
def paths(config=None,overrides=None):
 result=dict(DEFAULT_PATHS)
 config=config or os.environ.get('RESEARCH_SOLVER_CONFIG')
 if config:
  values=json.loads(Path(config).read_text());values=values.get('executables',values)
  if set(values)-set(result):raise ValueError('Unknown executable keys: '+str(set(values)-set(result)))
  result.update(values)
 result.update({k:v for k,v in (overrides or {}).items()if v is not None})
 for key,value in result.items():
  if not Path(value).is_absolute():raise ValueError(f'{key} must be an absolute executable path')
 return result
def paths_from_args(args):return paths(args.solver_config,{k:getattr(args,k)for k in DEFAULT_PATHS})
def identity(executable,version_args=('--version',)):
 p=Path(executable)
 if not p.is_absolute()or not os.access(p,os.X_OK):raise ValueError(f'Executable unavailable: {p}')
 result={'executable':str(p),'sha256':sha(p)}
 if version_args:
  r=subprocess.run([str(p),*version_args],text=True,capture_output=True,timeout=10)
  result.update(version_output=(r.stdout+r.stderr).strip(),version_returncode=r.returncode)
 return result

def measured(argv,out,name,seconds):
 """GNU time measures the exec'd child, avoiding inherited fork RSS peaks."""
 out=Path(out);out.mkdir(parents=True,exist_ok=True)
 argv=[str(x)for x in argv];start=time.monotonic();timed_out=False;sent_term=None
 resource_file=out/(name+'.resources');timer='/usr/bin/time'
 if not os.access(timer,os.X_OK):raise ValueError('Resource recorder unavailable: /usr/bin/time')
 fmt='RESOURCE_JSON {"user":%U,"system":%S,"rss_kib":%M,"elapsed":%e,"exit":%x}'
 wrapped=[timer,'-f',fmt,'-o',str(resource_file),'--',*argv]
 def descendants(pid):
  try:children=[int(x)for x in Path(f'/proc/{pid}/task/{pid}/children').read_text().split()]
  except (FileNotFoundError,ProcessLookupError):return []
  return [descendant for child in children for descendant in [child,*descendants(child)]]
 def terminate_children(pid,sig):
  children=descendants(pid)
  for child in reversed(children):
   try:os.kill(child,sig)
   except ProcessLookupError:pass
  if not children:
   try:os.kill(pid,sig)
   except ProcessLookupError:pass
 with(out/(name+'.stdout')).open('w')as stdout,(out/(name+'.stderr')).open('w')as stderr:
  p=subprocess.Popen(wrapped,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr)
  try:
   while p.poll()is None:
    now=time.monotonic()
    if now-start>seconds and sent_term is None:
     timed_out=True;sent_term=now;terminate_children(p.pid,signal.SIGTERM)
    elif sent_term is not None and now-sent_term>0.5:terminate_children(p.pid,signal.SIGKILL)
    time.sleep(0.01)
  except BaseException:
   terminate_children(p.pid,signal.SIGKILL);p.wait();raise
 lines=resource_file.read_text().splitlines()if resource_file.exists()else[]
 records=[json.loads(line[len('RESOURCE_JSON '):])for line in lines if line.startswith('RESOURCE_JSON ')]
 if len(records)!=1:raise RuntimeError('Missing per-executable resource record')
 usage=records[0]
 result={'argv':argv,'returncode':p.returncode,'timed_out':timed_out,'wall_seconds':time.monotonic()-start,
   'user_cpu_seconds':usage['user'],'system_cpu_seconds':usage['system'],
   'cpu_seconds':usage['user']+usage['system'],'peak_rss_kib':usage['rss_kib'],'process_wall_seconds':usage['elapsed'],
   'limit_seconds':seconds,'resource_recorder':{'executable':timer,'sha256':sha(timer),'cpu_precision_seconds':0.01},
   'stdout':str(out/(name+'.stdout')),'stderr':str(out/(name+'.stderr'))}
 write(out/(name+'.metrics.json'),result);return result

def read_cnf(path):
 n=None;expected=None;clauses=[];pending=[]
 with Path(path).open()as f:
  for line in f:
   line=line.strip()
   if not line or line.startswith('c'):continue
   if line.startswith('p '):
    _,kind,n,expected=line.split();assert kind=='cnf';n=int(n);expected=int(expected);continue
   for word in line.split():
    v=int(word)
    if v==0:clauses.append(pending);pending=[]
    else:pending.append(v)
 if n is None or pending or len(clauses)!=expected:raise ValueError('Invalid DIMACS header or clause count')
 if any(abs(v)>n for c in clauses for v in c):raise ValueError('DIMACS variable outside header')
 return n,clauses

def verify_assignment(cnf,model):
 n,clauses=read_cnf(cnf);values=set(model)
 if any(v==0 or abs(v)>n or -v in values for v in values):raise ValueError('Invalid or contradictory SAT assignment')
 if not all(any(v in values for v in clause)for clause in clauses):raise ValueError('SAT assignment does not satisfy the original CNF')
 return {'status':'verified','clauses':len(clauses),'variables':n}

def check_proof(cnf,proof,fmt,out,executables,seconds):
 out=Path(out);stages=[];artifacts={}
 def artifact(path):return {'path':str(path),'sha256':sha(path),'bytes':Path(path).stat().st_size}
 if not Path(proof).exists():return {'verified':False,'reason':'certificate missing','stages':[]}
 artifacts[fmt]=artifact(proof)
 derivation=None
 # For an input empty clause, CaDiCaL can emit an empty LRAT file and
 # DRAT-trim can return a nonzero exit even after reporting trivial UNSAT.
 # Preserve the solver output; independently check an explicit LRAT step
 # citing the original empty clause. Never infer validity from a status log.
 _,clauses=read_cnf(cnf)
 empty_id=next((i for i,c in enumerate(clauses,1)if not c),None)
 if empty_id is not None:
  out.mkdir(parents=True,exist_ok=True)
  artifacts['solver_'+fmt]=artifacts.pop(fmt)
  proof=out/'input_empty_clause.lrat'
  Path(proof).write_text(f'{len(clauses)+1} 0 {empty_id} 0\n')
  fmt='lrat'
  derivation={'kind':'input_empty_clause','input_clause_id':empty_id,
              'generator':'solver_backend.py','source_sha256':sha(__file__)}
 del clauses
 if fmt=='drat':
  lrat=out/'checked.lrat';exe=executables['drat_trim'];ident=identity(exe,())
  m=measured([exe,cnf,proof,'-L',lrat],out,'drat_check',seconds)
  txt=Path(m['stdout']).read_text(errors='replace').replace('\r','\n')
  m['checker']=ident;m['verified']=not m['timed_out']and m['returncode']==0 and bool(re.search(r'(?m)^[sc]\s+VERIFIED\s*$',txt))
  stages.append(m)
  if not m['verified']:return {'verified':False,'stages':stages,'certificates':artifacts}
 else:lrat=Path(proof)
 artifacts['lrat']=artifact(lrat);exe=executables['lrat_check'];ident=identity(exe,())
 m=measured([exe,cnf,lrat],out,'lrat_check',seconds)
 txt=Path(m['stdout']).read_text(errors='replace').replace('\r','\n')
 m['checker']=ident;m['verified']=not m['timed_out']and m['returncode']==0 and bool(re.search(r'(?m)^[sc]\s+VERIFIED\s*$',txt))
 stages.append(m)
 return {'verified':m['verified'],'stages':stages,'certificates':artifacts,'explicit_derivation':derivation,
  'verification_wall_seconds':sum(s['wall_seconds']for s in stages),'verification_cpu_seconds':sum(s['cpu_seconds']for s in stages)}

def solve_cnf(cnf,out,backend='cadical-native',seconds=300,seed=0,executables=None,proof_format='drat',proof_seconds=300,require_proof=True):
 cnf=Path(cnf).absolute();out=Path(out).absolute();out.mkdir(parents=True,exist_ok=True)
 if(out/'backend.json').exists():raise ValueError('Refusing to overwrite a completed backend attempt')
 ex=executables or paths();assert backend in BACKENDS and seed>=0
 result={'backend':backend,'cnf_sha256':sha(cnf),'requested_seed':seed,'parameters':{},'proof_eligible':False,
         'backend_source_sha256':sha(__file__)}
 proof=out/('proof.'+proof_format)
 if backend.endswith('-native'):
  key=backend.split('-')[0]
  if proof_format=='lrat'and key!='cadical':raise ValueError('Direct LRAT is supported only by native CaDiCaL')
  argv=[ex[key],f'--seed={seed}','--no-binary']
  if proof_format=='lrat':argv.append('--lrat')
  argv += [str(cnf),str(proof)]
  result.update(solver_identity=identity(ex[key]),effective_seed=seed,parameters={'seed':seed,'binary':False,'proof_format':proof_format})
 else:
  import pysolvers
  result['solver_identity']={'python_sat':importlib.metadata.version('python-sat'),'backend':backend,'solver_version':{'cadical300':'3.0.0','kissat404':'4.0.4'}[backend],'extension':pysolvers.__file__,'sha256':sha(pysolvers.__file__)}
  result['effective_seed']=seed if backend=='cadical300'else None
  if backend=='kissat404':result['seed_note']='PySAT Kissat exposes no seed setter; uses its bundled default.'
  if proof_format=='lrat':raise ValueError('Bundled backends use DRAT; choose drat')
  argv=[sys.executable,str(Path(__file__).absolute()),'--worker','--cnf',str(cnf),'--backend',backend,'--out',str(out),'--seed',str(seed)]
  result['parameters']={'seed':result['effective_seed'],'with_proof':backend=='cadical300'}
 m=measured(argv,out,'solver',seconds);result['metrics']=m
 if m['timed_out']:result.update(status='unknown',reason='wall-clock limit')
 elif backend.endswith('-native'):
  txt=Path(m['stdout']).read_text(errors='replace')
  statuses=re.findall(r'(?m)^s (SATISFIABLE|UNSATISFIABLE|UNKNOWN)\s*$',txt)
  if m['returncode']==10 and statuses==['SATISFIABLE']:
   model=[int(v)for line in txt.splitlines()if line.startswith('v ')for v in line[2:].split()if int(v)]
   result.update(status='sat',model=model)
  elif m['returncode']==20 and statuses==['UNSATISFIABLE']:result['status']='unsat'
  elif m['returncode']==0 and statuses==['UNKNOWN']:result.update(status='unknown',reason='solver returned UNKNOWN')
  else:result.update(status='error',reason='solver exit/status mismatch')
 else:
  worker=out/'worker.json'
  if m['returncode']==0 and worker.exists():result.update(json.loads(worker.read_text()))
  else:result.update(status='error',reason='bundled solver worker failed')
 if result['status']=='sat':
  result['CNF_assignment']=verify_assignment(cnf,result['model']);write(out/'assignment.json',result['model'])
 if result['status']=='unsat':
  result['solver_status']='unsat'
  if backend=='kissat404'and require_proof:
   # Retain the bundled verdict/timing; a separate exact-input proof attempt
   # supplies a certificate without claiming PySAT Kissat emitted it.
   cross=solve_cnf(cnf,out/'certificate_crosscheck','cadical-native',seconds,seed,ex,'lrat',proof_seconds,True)
   result['certificate_crosscheck']={k:v for k,v in cross.items()if k!='model'}
   result['proof_eligible']=cross['status']=='unsat'and cross['proof_eligible']
  elif proof.exists():
   result['proof']=check_proof(cnf,proof,proof_format,out,ex,proof_seconds)
   result['proof_eligible']=result['proof']['verified']
  if require_proof and not result['proof_eligible']:result.update(status='error',reason='UNSAT lacks a verified certificate; raw verdict retained separately')
 write(out/'backend.json',{k:v for k,v in result.items()if k!='model'});return result

def sexpressions(text):
 tokens=re.findall(r'\|(?:[^|]|\\.)*\||\(|\)|[^\s()]+',text);position=0
 def read():
  nonlocal position
  token=tokens[position];position+=1
  if token!='(':return token
  row=[]
  while position<len(tokens)and tokens[position]!=')':row.append(read())
  if position==len(tokens):raise ValueError('Unclosed solver S-expression')
  position+=1;return row
 result=[]
 while position<len(tokens):result.append(read())
 return result

def sexpr(value):return '('+' '.join(map(sexpr,value))+')'if isinstance(value,list)else value

def solve_smt(query,out,seconds=300,seed=0,executables=None):
 query=Path(query).absolute();out=Path(out).absolute();out.mkdir(parents=True,exist_ok=True);ex=executables or paths()
 result={'backend':'bitwuzla-native','solver_identity':identity(ex['bitwuzla']),'query_sha256':sha(query),
  'requested_seed':seed,'effective_seed':seed,'parameters':{'seed':seed,'time_limit_ms':int(seconds*1000),'print_model':True,'check_model':True},'proof_eligible':False}
 argv=[ex['bitwuzla'],f'--seed={seed}',f'--time-limit={int(seconds*1000)}','--produce-models','--print-model','--check-model',query]
 m=measured(argv,out,'solver',seconds+5);result['metrics']=m
 txt=Path(m['stdout']).read_text(errors='replace');statuses=re.findall(r'(?m)^(sat|unsat|unknown)\s*$',txt)
 if m['timed_out']:result.update(status='unknown',reason='wall-clock limit')
 elif m['returncode']!=0 or len(statuses)!=1:result.update(status='error',reason='SMT exit/status mismatch')
 else:result['status']=statuses[0]
 if result['status']=='sat':
  definitions=[]
  def visit(node):
   if isinstance(node,list):
    if node and node[0]=='define-fun':
     if len(node)!=5 or node[2]!=[]:raise ValueError('Only finite constant models are supported')
     definitions.append((node[1],node[4]))
    else:
     for child in node:visit(child)
  for row in sexpressions(txt):visit(row)
  if not definitions:raise ValueError('SAT without a complete constant model')
  assignment=out/'assignment.smt2';assignment.write_text(''.join('(assert (= '+name+' '+sexpr(value)+'))\n'for name,value in definitions))
  result['assignment_file']=str(assignment)
 elif result['status']=='unsat':result['evidence']='raw SMT verdict; no independently verified certificate from this invocation'
 write(out/'backend.json',result);return result

def worker(a):
 from pysat.solvers import Solver
 n,clauses=read_cnf(a.cnf);start=time.monotonic()
 with Solver(name=a.backend,bootstrap_with=clauses,with_proof=a.backend=='cadical300')as s:
  if a.backend=='cadical300':s.configure({'seed':a.seed})
  begun=time.monotonic();answer=s.solve();r={'status':'sat'if answer is True else'unsat'if answer is False else'unknown','solver_internal_wall_seconds':time.monotonic()-begun}
  try:r['stats']=s.accum_stats()
  except NotImplementedError:r['stats']=None;r['stats_note']='Internal statistics unavailable from this bundled backend; external resource metrics retained.'
  if answer:r['model']=s.get_model()
  elif answer is False and a.backend=='cadical300':(a.out/'proof.drat').write_text('\n'.join(s.get_proof())+'\n')
 write(a.out/'worker.json',r)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--worker',action='store_true');p.add_argument('--cnf',type=Path);p.add_argument('--out',type=Path,required=True);p.add_argument('--backend',choices=BACKENDS,default='cadical-native');p.add_argument('--seconds',type=float,default=300);p.add_argument('--proof-seconds',type=float,default=300);add_arguments(p);a=p.parse_args()
 if a.worker:worker(a)
 else:
  r=solve_cnf(a.cnf,a.out,a.backend,a.seconds,a.seed,paths_from_args(a),a.proof_format,a.proof_seconds)
  print(json.dumps({k:v for k,v in r.items()if k!='model'}))
