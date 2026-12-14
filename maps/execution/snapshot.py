"""Typed JSON state for solver checkpoints; never executes serialized code."""
from collections import defaultdict
from .artifacts import save,read


def encode(value):
    if isinstance(value,defaultdict):return {'type':'defaultdict','factory':{list:'list',set:'set',dict:'dict'}[value.default_factory],'items':[[encode(k),encode(v)] for k,v in value.items()]}
    if isinstance(value,dict):return {'type':'dict','items':[[encode(k),encode(v)] for k,v in value.items()]}
    if isinstance(value,(tuple,list,set)):return {'type':type(value).__name__,'items':[encode(v) for v in value]}
    if value is None or isinstance(value,(str,int,float,bool)):return value
    raise TypeError('unsupported checkpoint value: '+type(value).__name__)


def decode(value):
    if not isinstance(value,dict):return value
    kind=value['type'];items=value['items']
    if kind in ('dict','defaultdict'):
        result={} if kind=='dict' else defaultdict({'list':list,'set':set,'dict':dict}[value['factory']])
        result.update((decode(k),decode(v)) for k,v in items);return result
    return {'tuple':tuple,'list':list,'set':set}[kind](decode(v) for v in items)


def save_object(path,obj):save(path,encode(vars(obj)))
def restore_object(path,obj):obj.__dict__.update(decode(read(path)));return obj
