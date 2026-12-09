#!/usr/bin/env python3
# Copyright (c) 2026 Christopher D. Long. SPDX-License-Identifier: MIT
"""Exact finite translation of the standard-inventory BMN integer gap model.

Each gap is in [0,36] because all are nonnegative and sum to 36. Each orbit
rank is in [1,4]. Interval propagation bounds EVERY arithmetic subexpression;
one signed bit-vector width contains all intervals, so no operation wraps.
Unsupported arithmetic is rejected, not abstracted. See SOLVER_INTEGRATION.md.
"""
from pathlib import Path
import hashlib,json,shutil,time
import z3 as z
import solver_backend as backend

def write(path,value):backend.write(path,value)

def compile_query(solver,details,out):
 out=Path(out);out.mkdir(parents=True,exist_ok=True)
 assertions=list(solver.assertions());variables=details['gaps']+details['orbit_ranks']
 # Reject accidental use on an unbounded or nonstandard inventory model.
 premise_atoms=[]
 def flatten(x):
  if z.is_and(x):
   for c in x.children():flatten(c)
  else:premise_atoms.append(z.simplify(x).sexpr())
 for assertion in assertions:flatten(assertion)
 required=[g>=0 for g in details['gaps']]+[z.Sum(details['gaps'])==36]
 required += [condition for rank in details['orbit_ranks']for condition in (rank>=1,rank<=4)]
 assert all(z.simplify(condition).sexpr()in premise_atoms for condition in required),'Missing explicit standard-inventory premises'
 bounds={v.get_id():(0,36)for v in details['gaps']};bounds.update({v.get_id():(1,4)for v in details['orbit_ranks']})
 intervals={};nodes={};memo={}
 def interval(x):
  key=x.get_id();nodes[key]=x
  if key in intervals:return intervals[key]
  k=x.decl().kind()
  if z.is_int_value(x):r=(x.as_long(),)*2
  elif key in bounds:r=bounds[key]
  elif k==z.Z3_OP_ADD:
   children=[interval(c)for c in x.children()];r=(sum(a for a,b in children),sum(b for a,b in children))
  elif k==z.Z3_OP_SUB:
   children=[interval(c)for c in x.children()];r=(children[0][0]-sum(b for a,b in children[1:]),children[0][1]-sum(a for a,b in children[1:]))
  elif k==z.Z3_OP_UMINUS:a,b=interval(x.arg(0));r=(-b,-a)
  elif k==z.Z3_OP_MUL:
   r=(1,1)
   for c in x.children():
    a,b=interval(c);ends=[r[0]*a,r[0]*b,r[1]*a,r[1]*b];r=(min(ends),max(ends))
  elif k==z.Z3_OP_ITE:
   walk(x.arg(0));a,b=interval(x.arg(1));c,d=interval(x.arg(2));r=(min(a,c),max(b,d))
  else:raise ValueError('Unsupported finite integer expression: '+x.sexpr())
  intervals[key]=r;return r
 def walk(x):
  if z.is_int(x):interval(x)
  else:
   for c in x.children():walk(c)
 for assertion in assertions:walk(assertion)
 for v in variables:interval(v)
 lo=min(a for a,b in intervals.values());hi=max(b for a,b in intervals.values());width=2
 while not(-2**(width-1)<=lo and hi<2**(width-1)):width+=1
 def translate(x):
  key=x.get_id()
  if key in memo:return memo[key]
  k=x.decl().kind();cs=x.children()
  if z.is_int_value(x):value=z.BitVecVal(x.as_long(),width)
  elif key in bounds:value=z.BitVec('finite_'+str(x),width)
  elif z.is_true(x)or z.is_false(x):value=x
  elif k==z.Z3_OP_ADD:value=sum((translate(c)for c in cs),z.BitVecVal(0,width))
  elif k==z.Z3_OP_SUB:
   value=translate(cs[0])
   for c in cs[1:]:value=value-translate(c)
  elif k==z.Z3_OP_UMINUS:value=-translate(cs[0])
  elif k==z.Z3_OP_MUL:
   value=z.BitVecVal(1,width)
   for c in cs:value=value*translate(c)
  elif k==z.Z3_OP_ITE:value=z.If(*(translate(c)for c in cs))
  elif k==z.Z3_OP_AND:value=z.And(*(translate(c)for c in cs))
  elif k==z.Z3_OP_OR:value=z.Or(*(translate(c)for c in cs))
  elif k==z.Z3_OP_NOT:value=z.Not(translate(cs[0]))
  elif k in (z.Z3_OP_EQ,z.Z3_OP_LE,z.Z3_OP_GE,z.Z3_OP_LT,z.Z3_OP_GT,z.Z3_OP_DISTINCT):
   tc=[translate(c)for c in cs]
   if k==z.Z3_OP_EQ:value=tc[0]==tc[1]
   elif k==z.Z3_OP_LE:value=tc[0]<=tc[1]
   elif k==z.Z3_OP_GE:value=tc[0]>=tc[1]
   elif k==z.Z3_OP_LT:value=tc[0]<tc[1]
   elif k==z.Z3_OP_GT:value=tc[0]>tc[1]
   else:value=z.Distinct(*tc)
  else:raise ValueError('Unsupported finite expression: '+x.sexpr())
  memo[key]=value;return value
 # Original constraints remain intact; the explicit bounds are consequences
 # of this runner's fixed standard inventory. No unrestricted-C use is allowed.
 bv=z.Solver();bv.add(*(translate(a)for a in assertions))
 for v in variables:
  low,high=bounds[v.get_id()];bv.add(translate(v)>=low,translate(v)<=high)
 (out/'original.smt2').write_text(solver.to_smt2());(out/'query.smt2').write_text(bv.to_smt2())
 (out/'intervals.json').write_text(json.dumps({'width':width,'minimum':lo,'maximum':hi,'intervals':[
  {'expression':nodes[key].sexpr(),'min':value[0],'max':value[1]}for key,value in intervals.items()]},indent=2)+'\n')
 start=time.monotonic();goal=z.Goal();goal.add(*bv.assertions());goals=z.Then('simplify','propagate-values','bit-blast','tseitin-cnf')(goal)
 assert len(goals)==1;goal=goals[0];atoms=[];indices={};clauses=[]
 for clause in goal:
  if z.is_true(clause):continue
  if z.is_false(clause):clauses.append([]);continue
  row=[]
  for literal in (clause.children()if z.is_or(clause)else[clause]):
   atom=literal.arg(0)if z.is_not(literal)else literal
   if not(z.is_const(atom)and z.is_bool(atom)and atom.decl().kind()==z.Z3_OP_UNINTERPRETED):raise ValueError('Non-Boolean CNF atom: '+str(atom))
   if atom.get_id()not in indices:atoms.append(atom);indices[atom.get_id()]=len(atoms)
   row.append((-1 if z.is_not(literal)else 1)*indices[atom.get_id()])
  clauses.append(row)
 cnf=out/'query.cnf'
 with cnf.open('w')as f:
  f.write(f'p cnf {len(atoms)} {len(clauses)}\n')
  for c in clauses:f.write(' '.join(map(str,c))+' 0\n')
 sources={name:backend.sha(Path(__file__).parent/name)for name in ('finite_sat.py','solver_backend.py','prove_minimum.py','verify_unique38.py')}
 src=out/'source';src.mkdir(exist_ok=True)
 for name in sources:shutil.copy2(Path(__file__).parent/name,src/name)
 meta={'status':'compiled','translation':'signed bounded integers with interval-checked nonoverflow',
  'variables':len(atoms),'clauses':len(clauses),'width':width,'seconds':time.monotonic()-start,
  'theory_free_atoms_checked':True,'source_sha256':sources,'z3':z.get_version_string(),
  'standard_inventory_premises_checked':True,
  'original_sha256':backend.sha(out/'original.smt2'),'query_sha256':backend.sha(out/'query.smt2'),'cnf_sha256':backend.sha(cnf)}
 write(out/'COMPILE.json',meta)
 return {'out':out,'cnf':cnf,'atoms':atoms,'goal':goal,'bv':bv,'variables':variables,
         'mapped':[translate(v)for v in variables],'original':assertions,'metadata':meta}

def solve_compiled(compiled,out,name,seconds=300,seed=0,executables=None,proof_format='drat',verifier=None):
 out=Path(out);out.mkdir(parents=True,exist_ok=True);ex=executables or backend.paths()
 if name=='bitwuzla-native':
  result=backend.solve_smt(compiled['out']/'query.smt2',out,seconds,seed,ex)
  if result['status']=='sat':
   checker=z.Solver();checker.set(timeout=30000);checker.from_string(compiled['bv'].to_smt2()+Path(result['assignment_file']).read_text())
   assert checker.check()==z.sat,'Native SMT assignment failed original bit-vector formula';m=checker.model()
  elif result['status']=='unsat':
   proof=backend.solve_cnf(compiled['cnf'],out/'certificate_crosscheck','cadical-native',seconds,seed,ex,'lrat',seconds)
   result['certificate_crosscheck']={k:v for k,v in proof.items()if k!='model'};result['proof_eligible']=proof['status']=='unsat'and proof['proof_eligible']
   if not result['proof_eligible']:result.update(status='error',reason='SMT UNSAT was not certified on the exact CNF')
 else:
  result=backend.solve_cnf(compiled['cnf'],out,name,seconds,seed,ex,proof_format,seconds)
  if result['status']=='sat':
   assignment=set(result['model']);bm=z.Model()
   for i,atom in enumerate(compiled['atoms']):bm.update_value(atom.decl(),z.BoolVal(i+1 in assignment))
   m=compiled['goal'].convert_model(bm)
 model=None
 if result['status']=='sat':
  model=z.Model();bindings={}
  for variable,mapped in zip(compiled['variables'],compiled['mapped']):
   value=m.eval(mapped,model_completion=True).as_signed_long();bindings[str(variable)]=value;model.update_value(variable.decl(),z.IntVal(value))
  assert all(z.is_true(z.simplify(model.eval(a,model_completion=True)))for a in compiled['original']),'SAT model fails exact integer constraints'
  write(out/'integer_assignment.json',bindings)
  if verifier is None:raise ValueError('A mathematical witness verifier is mandatory for BMN SAT')
  witness=verifier(model);write(out/'WITNESS.json',witness);result['literal_replay']='verified'
  result['original_integer_constraints']='verified'
 result['compiled_input']=str(compiled['out']);result['cnf_sha256']=compiled['metadata']['cnf_sha256']
 write(out/'RESULT.json',{k:v for k,v in result.items()if k!='model'})
 return result,model

class FiniteSolver:
 def __init__(self,solver,details,out,name,seconds,seed,executables,proof_format,verifier):
  self.solver=solver;self.details=details;self.out=Path(out);self.name=name;self.seconds=seconds;self.seed=seed;self.executables=executables;self.proof_format=proof_format;self.verifier=verifier;self.number=0;self.last=None;self.last_model=None
 def add(self,*args):self.solver.add(*args)
 def check(self):
  self.number+=1;out=self.out/f'query_{self.number:04d}'
  compiled=compile_query(self.solver,self.details,out/'input')
  self.last,self.last_model=solve_compiled(compiled,out/'solve',self.name,self.seconds,self.seed,self.executables,self.proof_format,self.verifier)
  return {'sat':z.sat,'unsat':z.unsat}.get(self.last['status'],z.unknown)
 def model(self):return self.last_model
 def reason_unknown(self):return json.dumps(self.last)
