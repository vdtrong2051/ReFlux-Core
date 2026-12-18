"""A01/A02/A06 source topology, independent of SUMO shape trimming."""
from dataclasses import dataclass
from collections import defaultdict, Counter

@dataclass(frozen=True)
class Cycle:
    ways: tuple[str,...]
    nodes: tuple[str,...]

def extract_cycles(ways, *, allow_open=False):
    directed={}
    for w in ways:
        if w["tags"].get("junction")!="roundabout": continue
        if w["directions"] not in (["forward"],["backward"]):
            raise ValueError("ambiguous roundabout direction: "+w["id"])
        nodes=tuple(w["nodes"] if w["directions"]==["forward"] else reversed(w["nodes"]))
        if len(nodes)<2: raise ValueError("empty way")
        directed[w["id"]]=nodes
    by_start=defaultdict(list);by_end=defaultdict(list)
    for k,n in directed.items():
        by_start[n[0]].append(k);by_end[n[-1]].append(k)
    for n in set(by_start)|set(by_end):
        if len(by_start[n])>1 or len(by_end[n])>1 or (not allow_open and not (by_start[n] and by_end[n])):
            raise ValueError("non-cyclic/ambiguous roundabout endpoint "+n)
    left=set(directed);out=[]
    # Open arcs remain ordinary directed sections in the chain fitter.
    if allow_open:
        for node in by_start:
            if by_end[node]:continue
            while by_start.get(node):
                edge=by_start[node][0]
                left.remove(edge)
                node=directed[edge][-1]
    while left:
        k=min(left,key=int);start=directed[k][0];ids=[];nodes=[]
        while k in left:
            left.remove(k);ids.append(k);n=directed[k];nodes.extend(n[:-1])
            if n[-1]==start:break
            k=by_start[n[-1]][0]
        if n[-1]!=start or len(set(nodes))!=len(nodes) or len(nodes)<3:
            raise ValueError("non-simple source cycle "+str(ids))
        out.append(Cycle(tuple(ids),tuple(nodes+[start])))
    return out

@dataclass(frozen=True)
class Section:
    id: str
    way: str
    nodes: tuple[str,...]
    directed_ids: tuple[str,...]
    signature: tuple

def physical_sections(canonical):
    ways={w["id"]:w for w in canonical["ways"]}
    grouped=defaultdict(list)
    for e in canonical["edges"]:
        nodes=tuple(e["shape_nodes"])
        if e["direction"]=="backward":nodes=nodes[::-1]
        grouped[(e["source_way"],nodes)].append(e)
    out=[]
    for (way,n),es in sorted(grouped.items()):
        w=ways[way];st=w["structure"]
        # Conservative signature: only merge direction-compatible sections.
        sig=(w["tags"].get("highway"),w["tags"].get("name"),tuple(w["directions"]),
             w["lanes"]["forward"],w["lanes"]["backward"],w["lanes"]["total"],
             st["layer"],st["bridge"],st["tunnel"],st["ramp_candidate"],
             tuple(sorted(w.get("access_intent",{}).items())),
             w["tags"].get("junction"),w["tags"].get("maxspeed"))
        ids=tuple(sorted(e["id"] for e in es))
        out.append(Section(ids[0],way,n,ids,sig))
    if sum(len(s.directed_ids) for s in out)!=len(canonical["edges"]):
        raise ValueError("directed inventory not conserved")
    return out

def reconstruct_chains(sections, protected_nodes=()):
    incident=defaultdict(list);start=defaultdict(list);end=defaultdict(list)
    for s in sections:
        incident[s.nodes[0]].append(s.id);incident[s.nodes[-1]].append(s.id)
        start[s.nodes[0]].append(s);end[s.nodes[-1]].append(s)
    blocked=set(protected_nodes);left={s.id:s for s in sections};out=[]
    def successor(s):
        n=s.nodes[-1];c=start[n]
        if n in blocked or len(incident[n])!=2 or len(c)!=1:return None
        q=c[0]
        if q.signature!=s.signature or q.id==s.id:return None
        return q
    def predecessor(s):
        n=s.nodes[0];c=end[n]
        if n in blocked or len(incident[n])!=2 or len(c)!=1:return None
        q=c[0]
        if q.signature!=s.signature or q.id==s.id:return None
        return q
    for s in sections:
        if s.id not in left:continue
        if s.signature[-2]=="roundabout":
            out.append((left.pop(s.id),));continue
        chain=[left.pop(s.id)]
        while (q:=successor(chain[-1])) is not None and q.id in left:
            chain.append(left.pop(q.id))
        before=[]
        while (q:=predecessor(chain[0] if not before else before[-1])) is not None and q.id in left:
            before.append(left.pop(q.id))
        out.append(tuple(before[::-1]+chain))
    if Counter(s.id for chain in out for s in chain)!=Counter(s.id for s in sections):
        raise ValueError("chain conservation")
    return out
