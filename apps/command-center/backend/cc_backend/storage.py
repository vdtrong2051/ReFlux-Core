"""Separate SQLite ownership; atomic registry mutations and audit records."""
import contextlib
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

KINDS = ('IOC','EDGE_STATION','COMMAND_UAV','SIGNAL_UAV','GUIDE_UAV','SCOUT_UAV','GROUND_INFRASTRUCTURE','ZONE')


def utc():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            ver=db.execute('PRAGMA user_version').fetchone()[0]
            if ver==0:
                db.executescript('''BEGIN IMMEDIATE;
                CREATE TABLE registry(id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('IOC','EDGE_STATION','COMMAND_UAV','SIGNAL_UAV','GUIDE_UAV','SCOUT_UAV','GROUND_INFRASTRUCTURE','ZONE')), name TEXT NOT NULL, parent_id TEXT REFERENCES registry(id) ON DELETE RESTRICT, zone_id TEXT REFERENCES registry(id) ON DELETE RESTRICT, availability TEXT NOT NULL CHECK(availability IN ('AVAILABLE','UNAVAILABLE','UNKNOWN')), capabilities TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE events(id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE audit(id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, entity_id TEXT NOT NULL, before_json TEXT, after_json TEXT);
                PRAGMA user_version=1;
                COMMIT;''')
                ver=1
            if ver==1:
                db.executescript('BEGIN IMMEDIATE; ALTER TABLE registry ADD COLUMN spatial TEXT; PRAGMA user_version=2; COMMIT;')
            elif ver!=2:
                raise RuntimeError('unsupported SQLite schema version')
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise RuntimeError('SQLite integrity check failed')

    @contextlib.contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=3)
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:yield db
        finally:db.close()

    @staticmethod
    def row(r):
        if r is None:return None
        d=dict(r);d['capabilities']=json.loads(d['capabilities']);d['provenance']='configured';d['observed_status']=None;d['spatial']=json.loads(d['spatial']) if d['spatial'] is not None else None
        return d

    def list(self):
        with self.connect() as db:return [self.row(x) for x in db.execute('SELECT * FROM registry ORDER BY id')]

    def put(self, id_, data):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old=self.row(db.execute('SELECT * FROM registry WHERE id=?',(id_,)).fetchone())
            if old and old['kind']!=data['kind']:raise ValueError('kind immutable; remove and recreate explicitly')
            parent=data['parent_id'];zone=data['zone_id'];kind=data['kind']
            allowed={'EDGE_STATION':('IOC',),'COMMAND_UAV':('EDGE_STATION',),'SIGNAL_UAV':('COMMAND_UAV','EDGE_STATION'),'GUIDE_UAV':('COMMAND_UAV','EDGE_STATION'),'SCOUT_UAV':('COMMAND_UAV','EDGE_STATION'),'GROUND_INFRASTRUCTURE':('EDGE_STATION',),'ZONE':('IOC',)}
            if parent:
                p=db.execute('SELECT kind FROM registry WHERE id=?',(parent,)).fetchone()
                if parent==id_ or not p or p[0] not in allowed.get(kind,()):raise ValueError('invalid parent relationship')
            if zone:
                z=db.execute('SELECT kind FROM registry WHERE id=?',(zone,)).fetchone()
                if zone==id_ or not z or z[0]!='ZONE' or kind=='ZONE':raise ValueError('invalid assigned zone')
            db.execute('''INSERT INTO registry(id,kind,name,parent_id,zone_id,availability,capabilities,updated_at,spatial) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,parent_id=excluded.parent_id,zone_id=excluded.zone_id,availability=excluded.availability,capabilities=excluded.capabilities,updated_at=excluded.updated_at,spatial=excluded.spatial''',
                       (id_,kind,data['name'],parent,zone,data['availability'],json.dumps(data['capabilities'],ensure_ascii=False),utc(),json.dumps(data.get('spatial'),ensure_ascii=False,allow_nan=False) if data.get('spatial') is not None else None))
            new=self.row(db.execute('SELECT * FROM registry WHERE id=?',(id_,)).fetchone())
            self._audit(db,'update' if old else 'create',id_,old,new)
            return new

    def delete(self,id_):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old=self.row(db.execute('SELECT * FROM registry WHERE id=?',(id_,)).fetchone())
            if not old:raise KeyError(id_)
            db.execute('DELETE FROM registry WHERE id=?',(id_,))
            self._audit(db,'delete',id_,old,None)

    @staticmethod
    def _audit(db,action,id_,before,after):
        db.execute('INSERT INTO audit(at,action,entity_id,before_json,after_json) VALUES(?,?,?,?,?)',(utc(),action,id_,json.dumps(before,ensure_ascii=False),json.dumps(after,ensure_ascii=False)))
        db.execute('INSERT INTO events(at,kind,detail) VALUES(?,?,?)',(utc(),'registry.'+action,id_))

    def event(self,kind,detail):
        with self.connect() as db:db.execute('INSERT INTO events(at,kind,detail) VALUES(?,?,?)',(utc(),kind,detail))

    def history(self,table,limit):
        if table not in ('events','audit'):raise ValueError('invalid history')
        with self.connect() as db:return [dict(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY id DESC LIMIT ?',(limit,))]

    def backup(self,target):
        target=Path(target)
        if target.resolve()==self.path.resolve():raise ValueError('backup must be separate')
        if target.exists():raise FileExistsError(target)
        with self.connect() as src, contextlib.closing(sqlite3.connect(target)) as dst:src.backup(dst)
