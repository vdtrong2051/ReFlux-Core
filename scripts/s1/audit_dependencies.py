"""Read-only ST-A dependency inventory; candidates are not deletion permission.

Resolve repo Python modules (including legacy script/backend roots), relative imports,
qualified symbol use and literal paths. Record non-static calls separately. This is
not a runtime call graph or proof of global reachability. Never execute scanned code.
"""
from __future__ import annotations
import argparse
import ast
from collections import defaultdict, Counter
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tokenize

LEGACY = ('maps/compiler/', 'maps/physical/', 'scripts/s1/b3_final/')
ROOTS = ('', 'scripts', 'tests/unit', 'tests/integration',
         'apps/urban-simulator/backend', 'apps/command-center/backend')
CODE_EXT = {'.py', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.ps1', '.cmd', '.bat', '.sh'}
TEXT_EXT = CODE_EXT | {'.json', '.toml', '.ini', '.cfg', '.yml', '.yaml', '.xml', '.md', '.txt'}
IGNORE_EXTERNAL = {'.git', '.state', 'payload', '__pycache__', 'node_modules', 'Evidence', 'Data', 'Cache', 'Environment', '.venv'}
LIMIT = 2_000_000
JS_IMPORT = re.compile(r'''(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bexport\s+[^\n;]*?\bfrom\s*)(['"])(\.[^'"\n]+)\1''')
SCRIPT_PATH = re.compile(r'''(?<![\w.-])(?:[\w.-]+[/\\])+[\w.-]+\.(?:py|ps1|mjs|cjs|js|ts|tsx|sh|cmd|bat)(?![\w.-])''',re.I)
DYNAMIC = {'importlib.import_module','__import__','runpy.run_module','runpy.run_path','exec','eval','subprocess.run','subprocess.Popen','subprocess.call','subprocess.check_call','subprocess.check_output','os.system','os.execv','os.spawnv'}

def git_files(root):
    data = subprocess.check_output(['git','-C',str(root),'ls-files','-z','--cached','--others','--exclude-standard'])
    return sorted({os.fsdecode(x) for x in data.split(b'\0') if x})

def category(name):
    if name.startswith('config/provenance/') or name.startswith('docs/') or name.endswith('.md'):
        return 'historical_or_documentation'
    if name.startswith('tests/') or '/tests/' in name:
        return 'test'
    if name.startswith('.github/'):
        return 'ci'
    if name.startswith('external:'):
        return 'external_setup_candidate'
    if PurePosixPath(name).suffix in CODE_EXT:
        return 'executable_candidate'
    return 'configuration_or_data'

def aliases_for(path):
    if not path.endswith('.py'):return []
    out=[]
    for prefix in ROOTS:
        if prefix and not path.startswith(prefix+'/'):continue
        rel=path[len(prefix)+1:] if prefix else path
        if rel.endswith('/__init__.py'):rel=rel[:-12]
        else:rel=rel[:-3]
        parts=rel.split('/')
        if parts and all(p.isidentifier() for p in parts):out.append('.'.join(parts))
    return sorted(set(out))

def qualified(node):
    if isinstance(node,ast.Name):return node.id
    if isinstance(node,ast.Attribute):
        base=qualified(node.value)
        return base+'.'+node.attr if base else None
    return None

def write_json(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')

def audit(root, paths=None, external=None):
    root=Path(root).resolve();paths=sorted(set(git_files(root) if paths is None else paths))
    files=set(paths);modules=defaultdict(set);symbols={};trees={};errors=[];omitted=[]
    edges=set();references=set();dynamic=[];historical=[];unresolved=[]
    for p in paths:
        for mod in aliases_for(p):modules[mod].add(p)
    def record(src,dst,kind,line=0,symbol=''):
        if src==dst:return
        edges.add((src,dst,kind,line,symbol))
    def resolve_module(src,mod,kind,line,symbol=''):
        if not mod:return
        parts=mod.split('.')
        exact=modules.get(mod,set())
        # Parent __init__ may execute as well; ambiguous aliases kept, not guessed.
        for idx in range(1,len(parts)+1):
            for target in modules.get('.'.join(parts[:idx]),()):
                record(src,target,kind,line,symbol if idx==len(parts) else '')
        if not exact and parts[0] in {m.split('.')[0] for m in modules}:
            unresolved.append({'source':src,'module':mod,'line':line,'kind':kind})
    def package(src):
        mods=aliases_for(src)
        if not mods:return ''
        # Prefer conventional fully-qualified repo path, with backend path aliases
        # for apps containing hyphens. A bare script alias has no package.
        name=max(mods,key=lambda m:m.count('.'))
        return name if src.endswith('/__init__.py') else name.rpartition('.')[0]
    def scan_py(src,tree):
        bindings={}
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                for alias in node.names:
                    resolve_module(src,alias.name,'python_import',node.lineno)
                    bindings[alias.asname or alias.name.split('.')[0]]=alias.name if alias.asname else alias.name.split('.')[0]
            elif isinstance(node,ast.ImportFrom):
                mod=node.module or ''
                if node.level:
                    try:mod=importlib.util.resolve_name('.'*node.level+mod,package(src))
                    except (ImportError,ValueError):
                        unresolved.append({'source':src,'module':'.'*node.level+mod,'line':node.lineno,'kind':'relative_import'});continue
                resolve_module(src,mod,'python_from',node.lineno)
                for alias in node.names:
                    name=mod+'.'+alias.name if mod else alias.name
                    if name in modules:resolve_module(src,name,'python_from_module',node.lineno)
                    else:
                        for target in modules.get(mod,()):
                            record(src,target,'python_symbol_import',node.lineno,alias.name)
                            references.add((src,target,alias.name,'import',node.lineno))
                    if alias.name=='*':
                        dynamic.append({'source':src,'line':node.lineno,'kind':'star_import','name':mod})
                    else:bindings[alias.asname or alias.name]=name
        for node in ast.walk(tree):
            if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load):
                if node.id in symbols.get(src,{}):references.add((src,src,node.id,'local_name',node.lineno))
            if isinstance(node,(ast.Call,ast.Attribute)):
                n=qualified(node.func if isinstance(node,ast.Call) else node)
                if not n:continue
                head,sep,tail=n.partition('.');full=bindings.get(head,head)+(sep+tail if sep else '')
                if isinstance(node,ast.Call) and full in DYNAMIC:
                    literal=node.args[0].value if node.args and isinstance(node.args[0],ast.Constant) and isinstance(node.args[0].value,str) else None
                    # Do not retain arbitrary command/string contents (may contain secrets).
                    dynamic.append({'source':src,'line':node.lineno,'kind':'dynamic_call','name':full,'literal_module':literal if full in {'__import__','importlib.import_module','runpy.run_module'} and literal and re.fullmatch(r'[\w.]+',literal) else None})
                    if full in {'__import__','importlib.import_module','runpy.run_module'} and literal:resolve_module(src,literal,'dynamic_literal_import',node.lineno)
                parts=full.split('.')
                for idx in range(len(parts)-1,0,-1):
                    prefix='.'.join(parts[:idx]);sym=parts[idx]
                    if prefix in modules:
                        for target in modules[prefix]:
                            references.add((src,target,sym,'qualified_use',node.lineno));record(src,target,'python_symbol_use',node.lineno,sym)
                        break
    def scan_text(src,text):
        kind=category(src)
        for m in SCRIPT_PATH.finditer(text):
            raw=m.group().replace('\\','/');line=text.count('\n',0,m.start())+1
            candidates={raw} if raw in files else set()
            if not candidates:
                # Suffix matching captures root-relative references in PowerShell,
                # config and docs without asserting that the command is invoked.
                candidates={p for p in code_paths if raw.endswith('/'+p)}
            for target in candidates:
                if kind=='historical_or_documentation':historical.append({'source':src,'target':target,'line':line})
                else:record(src,target,'literal_path_candidate',line)
        for prefix in LEGACY:
            if prefix in text or prefix.rstrip('/').replace('/','.') in text or prefix.replace('/','\\') in text:
                if kind=='historical_or_documentation':historical.append({'source':src,'target':prefix,'line':0})
                else:legacy_text.append({'source':src,'target':prefix,'category':kind,'kind':'text_candidate'})
        if PurePosixPath(src).suffix in {'.js','.mjs','.cjs','.ts','.tsx','.jsx'}:
            for m in JS_IMPORT.finditer(text):
                path=m.group(2);parent=PurePosixPath(src).parent
                norm=os.path.normpath(str(parent/path)).replace('\\','/')
                opts=[norm]+[norm+x for x in ('.ts','.tsx','.js','.mjs','.jsx')]+[norm+'/index'+x for x in ('.ts','.tsx','.js','.mjs')]
                found=[p for p in opts if p in files]
                for p in found:record(src,p,'js_relative_import',text.count('\n',0,m.start())+1)
    code_paths=sorted(p for p in files if PurePosixPath(p).suffix in CODE_EXT)
    legacy_text=[];scanned=Counter()
    for p in paths:
        f=root/p
        if not f.is_file() or not f.resolve().is_relative_to(root) or f.is_symlink():
            omitted.append({'path':p,'reason':'missing_or_unsafe'});continue
        if f.suffix.lower() not in TEXT_EXT:continue
        if f.stat().st_size>LIMIT:
            omitted.append({'path':p,'reason':'size_limit'});continue
        try:
            if f.suffix=='.py':
                with tokenize.open(f) as stream:text=stream.read()
                tree=ast.parse(text,filename=p);trees[p]=tree
                symbols[p]={n.name:n.lineno for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
            else:text=f.read_text(encoding='utf-8-sig')
            scan_text(p,text);scanned[category(p)]+=1
        except (OSError,UnicodeError,SyntaxError) as exc:errors.append({'path':p,'type':type(exc).__name__,'line':getattr(exc,'lineno',None)})
    for p,tree in trees.items():scan_py(p,tree)
    if external is not None and Path(external).is_dir():
        ext=Path(external).resolve()
        for dp,ds,fs in os.walk(ext,followlinks=False):
            ds[:]=[d for d in sorted(ds) if d not in IGNORE_EXTERNAL and not (Path(dp)/d).is_symlink()]
            for n in sorted(fs):
                f=Path(dp)/n;src='external:'+f.relative_to(ext).as_posix()
                if f.suffix.lower() not in CODE_EXT or f.is_symlink():continue
                if f.stat().st_size>LIMIT:omitted.append({'path':src,'reason':'size_limit'});continue
                try:
                    text=f.read_text(encoding='utf-8-sig');scan_text(src,text)
                    if f.suffix=='.py':scan_py(src,ast.parse(text,filename=src))
                    scanned['external_setup_candidate']+=1
                except (OSError,UnicodeError,SyntaxError) as exc:errors.append({'path':src,'type':type(exc).__name__,'line':getattr(exc,'lineno',None)})
    rows=[{'source':a,'target':b,'kind':k,'line':l,'symbol':s,'category':category(a)} for a,b,k,l,s in sorted(edges)]
    refs=[{'source':a,'target':b,'symbol':s,'kind':k,'line':l,'category':category(a)} for a,b,s,k,l in sorted(references)]
    inbound=defaultdict(list)
    for row in rows:inbound[row['target']].append(row)
    referenced={(r['target'],r['symbol']) for r in refs}
    dead=[]
    for p,defs in sorted(symbols.items()):
        if category(p)!='executable_candidate':continue
        for name,line in sorted(defs.items()):
            if (p,name) not in referenced and not name.startswith('__'):
                dead.append({'path':p,'symbol':name,'line':line,'status':'REVIEW_ONLY_NO_STATIC_SYMBOL_REFERENCE','warning':'May be CLI, public API, callback, dynamic or external consumer.'})
    legacy={}
    for prefix in LEGACY:
        members=[p for p in paths if p.startswith(prefix)]
        legacy[prefix]={'files':members,'outside_consumers':[r for r in rows if r['target'].startswith(prefix) and not r['source'].startswith(prefix) and r['category']!='historical_or_documentation'],'text_candidates':[r for r in legacy_text if r['target']==prefix and not r['source'].startswith(prefix)],'provenance_mentions':[r for r in historical if r['target'].startswith(prefix)],'status':'REVIEW_ONLY'}
    return {'graph':{'schema':1,'scope':'static, conservative; no runtime reachability proof','files':paths,'python_modules':{k:sorted(v) for k,v in sorted(modules.items())},'edges':rows,'symbol_references':refs,'dynamic_calls':dynamic,'unresolved_internal_imports':unresolved,'historical_references':historical,'parse_errors':errors,'omitted':omitted,'scanned_counts':dict(scanned),'external_root_scanned':str(external) if external and Path(external).is_dir() else None,'external_exclusions':sorted(IGNORE_EXTERNAL)},'dead':{'status':'REVIEW_ONLY','no_static_symbol_reference':dead,'files_without_inbound_edges':[p for p in code_paths if not inbound[p]],'not_deletion_authorization':True},'legacy':legacy}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[2]);p.add_argument('--external',type=Path);p.add_argument('--out',required=True,type=Path);args=p.parse_args()
    args.out.mkdir(parents=True,exist_ok=True);r=audit(args.root,external=args.external)
    for key,name in [('graph','DEPENDENCY_GRAPH.json'),('dead','DEAD_CODE_REPORT.json'),('legacy','LEGACY_CONSUMERS.json')]:write_json(args.out/name,r[key])
    print(json.dumps({'files':len(r['graph']['files']),'edges':len(r['graph']['edges']),'parse_errors':len(r['graph']['parse_errors']),'review_only':True}))
if __name__=='__main__':main()
