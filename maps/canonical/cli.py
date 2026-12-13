"""B1 data pipeline. Build artifacts outside Git; verify actual artifact contents."""
from __future__ import annotations
import argparse, importlib.metadata, sys, traceback, inspect, shutil
from pathlib import Path
from . import model, sources, migration, geo


def main():
    p=argparse.ArgumentParser(); p.add_argument('--workspace',type=Path,required=True); p.add_argument('--setup',type=Path,required=True); p.add_argument('--run',type=Path,required=True); p.add_argument('--state',type=Path,required=True); p.add_argument('--mode',choices=['build','verify'],required=True); p.add_argument('--offline',action='store_true'); p.add_argument('--source-pbf'); p.add_argument('--source-md5'); p.add_argument('--source-url'); a=p.parse_args()
    root=a.workspace.resolve(); setup=a.setup.resolve(); run=a.run; run.mkdir(parents=True,exist_ok=True); checks={}; report=run/'canonical_checks.json'
    def check(name,fn):
        print('[CHECK]',name,flush=True)
        try:
            result=fn(); checks[name]={'status':'PASS','detail':result}; return result
        except (sources.BlockedData,OSError) as e:
            checks[name]={'status':'BLOCKED_DATA','detail':str(e)}; print(traceback.format_exc(),flush=True)
        except Exception as e:
            checks[name]={'status':'FAIL','detail':str(e)}; print(traceback.format_exc(),flush=True)
        finally: model.save(report,checks)
        return None
    def blocked(names,why):
        for name in names: checks[name]={'status':'BLOCKED','detail':why}
        model.save(report,checks)
    regions_config=model.load(root/'config/maps/canonical_regions.json'); overrides=model.load(root/'config/maps/canonical_overrides.json')
    regions=check('extent_baseline',lambda:migration.region_extent(root,regions_config['regions']))
    projection=check('crs_roundtrip',lambda:{k:geo.projection(r) for k,r in regions.items()}) if regions else None
    rows=check('source_inventory',lambda:sources.inventory(setup));
    if rows is not None:
        protected=model.load(root/'config/provenance/data_manifest.json')['tracked_files']; model.save(run/'repo_source_inventory.json',[r for r in protected if any(x in r['path'] for x in ('/gis/','/assets/','source.osm','elevation.json','restrictions.json','boundary.geojson'))]); model.save(run/'source_inventory.json',rows); checks['source_inventory']['detail']={'count':len(rows),'file':str(run/'source_inventory.json')}; model.save(report,checks)
    if regions is None or rows is None or projection is None: blocked(['source_acquisition','terrain_acquisition','canonical_packages','coverage','migration_readiness','reproducibility'],'inventory or extent failed'); return 1
    def get_source():
        if a.state.exists():
            pin=model.load(a.state); f=Path(pin['pbf']); r=pin['receipt']; model.require(f.is_file() and model.sha(f)==r['sha256'],'pinned PBF missing or changed'); return {'pbf':str(f),'receipt':r}
        if a.mode=='verify': raise sources.BlockedData('Build state missing')
        f,r=sources.acquire(setup,rows,a.offline,a.source_pbf,a.source_md5,a.source_url); pin={'pbf':str(f),'receipt':r}; model.save(a.state,pin); return pin
    pin=check('source_acquisition',get_source)
    # Terrain independently recoverable, do not block the OSM scan on a DEM error.
    def terrain_sources():
        historical={}
        for r in regions.values():
            m=model.load(root/'apps/urban-simulator/godot/rendering/gis'/r['id']/'manifest.json')
            for tile in m.get('dem_tiles',[]): historical.setdefault(tile['file'],[]).append(tile['sha256'])
        return sources.terrain(setup,regions,a.offline or a.mode=='verify',rows,historical)
    terrain=check('terrain_acquisition',terrain_sources)
    if pin is None: blocked(['canonical_packages','coverage','migration_readiness','reproducibility'],'PBF not verified'); return 1
    receipt=pin['receipt']; src=Path(pin['pbf']); version=importlib.metadata.version('osmium'); code_hashes={p.name:model.sha(p) for p in sorted((root/'maps/canonical').glob('*.py'))}
    inputs={'source_sha256':receipt['sha256'],'regions':regions,'overrides':overrides,'code_sha256':code_hashes,'osmium_version':version,'region_config_sha256':model.sha(root/'config/maps/canonical_regions.json'),'schema_sha256':model.sha(root/'config/maps/canonical.schema.json'),'projection':projection,'pyproj_version':importlib.metadata.version('pyproj'),'rasterio_version':importlib.metadata.version('rasterio'),'schema_version':1}
    revision='canonical-'+model.digest(inputs)[:20]; out=setup/'Data/Compiled'/revision; out.mkdir(parents=True,exist_ok=True)
    model.save(run/'revision.json',{'revision':revision,'directory':str(out),'inputs':inputs})
    def packages():
        # Raw cache is keyed independently of overrides, mapping, or renderer.
        extraction_code={fn.__name__:model.digest(inspect.getsource(fn)) for fn in (sources.extract,sources.scene_feature,model.intersects,model.is_road)}
        raw_key=model.digest({'source':receipt['sha256'],'regions':{k:r['bbox'] for k,r in regions.items()},'extract_code':extraction_code,'road_classes':sorted(model.ROAD),'osmium':version})
        cache=setup/'Cache/maps/canonical_raw'/raw_key; cache_receipt=cache/'raw_receipt.json'; raw_receipt=out/'raw_receipt.json'
        if raw_receipt.exists():
            raw_hashes=model.load(raw_receipt); model.require(set(raw_hashes)==set(regions),'raw cache inventory')
            for k,h in raw_hashes.items(): model.require(model.sha(out/k/'raw.json')==h,'raw package hash mismatch '+k)
        elif a.mode=='build':
            if cache_receipt.exists():
                raw_hashes=model.load(cache_receipt); model.require(set(raw_hashes)==set(regions),'raw cache inventory')
                for k,h in raw_hashes.items(): model.require(model.sha(cache/k/'raw.json')==h,'raw cache hash mismatch '+k)
                print('[REUSE] raw extraction cache',raw_key,flush=True)
            else:
                raw=sources.extract(src,regions)
                for k,r in raw.items(): model.save(cache/k/'raw.json',r)
                raw_hashes={k:model.sha(cache/k/'raw.json') for k in regions}; model.save(cache_receipt,raw_hashes)
            for k,h in raw_hashes.items():
                target=out/k/'raw.json'; target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists(): model.require(model.sha(target)==h,'raw package conflict '+k)
                else:
                    tmp=target.with_suffix('.json.tmp'); shutil.copyfile(cache/k/'raw.json',tmp); model.require(model.sha(tmp)==h,'raw copy mismatch'); tmp.replace(target)
            model.save(raw_receipt,raw_hashes)
        else: raise sources.BlockedData('raw extraction missing')
        counts={}
        for k,r in regions.items():
            raw=model.load(out/k/'raw.json'); model.require(not any(x['road'] for x in raw['missing_locations']),'road ways missing node locations '+k)
            relevant={w['id'] for w in raw['ways']}; changes=[x for x in overrides['changes'] if str(x['way_id']) in relevant]; data=model.canonicalize(raw,r,receipt['sha256'],{'schema_version':1,'changes':changes}); data['crs']['projected_model']=projection[k]; counts[k]=model.validate(data)
            model.require(counts[k]['roads']>0 and counts[k]['edges']>0,'empty canonical network '+k)
            f=out/k/'canonical.json'
            if f.exists(): model.require(model.sha(f)==model.digest(data),'canonical content differs '+k)
            elif a.mode=='build': model.save(f,data)
            else: raise sources.BlockedData('canonical missing '+k)
        allways={w['id'] for k in regions for w in model.load(out/k/'raw.json')['ways']}; model.require(all(str(x['way_id']) in allways for x in overrides['changes']),'override target absent from all ROIs')
        return counts
    pk=check('canonical_packages',packages)
    if pk is None: blocked(['coverage','migration_readiness','reproducibility'],'canonical package failure'); return 1
    def coverage():
        result={}; missing=[]
        for k in regions:
            d=model.load(out/k/'canonical.json'); ways=d['ways']; c=d['coverage']; counts={n:len(ids) for n,ids in c.items()}; structures={str(l):sum(w['structure']['layer']==l for w in ways) for l in (-1,0,1,2)}
            result[k]={'named_ways':counts,'portal_candidates':len(d['portal_way_candidates']),'layer_counts':structures,'ramp_candidates':sum(w['structure']['ramp_candidate'] for w in ways),'review_issues':d['issues'],'scope':'SOURCE_COVERAGE_ONLY; route connectivity and final native elevations in B2/B4/B5'}
            missing.extend(k+':'+n for n,ids in c.items() if not ids)
            if not d['portal_way_candidates']: missing.append(k+':approach/exit candidates')
            if k=='m01':
                result[k]['nga_ba_hue']=model.m01_structure_evidence(d)
                if not result[k]['nga_ba_hue']['ready']: missing.append(k+':Ngã ba Huế ring/flyover/ramp source evidence')
        model.save(run/'coverage.json',result)
        if missing: raise sources.BlockedData('Coverage requires source review: '+', '.join(missing))
        return {k:{'named_ways':v['named_ways'],'portal_candidates':v['portal_candidates'],'layer_counts':v['layer_counts']} for k,v in result.items()}
    check('coverage',coverage)
    def remap():
        result={}; total=0
        for k in regions:
            d=migration.inventory(root,k,model.load(out/k/'canonical.json')); f=out/k/'migration.json'
            if f.exists(): model.require(model.sha(f)==model.digest(d),'migration inventory mismatch '+k)
            elif a.mode=='build': model.save(f,d)
            else: raise sources.BlockedData('migration missing '+k)
            total+=len(d['devices']); result[k]={'devices':len(d['devices']),'route_files':len(d['route_inventory']),'unresolved_route_edge_ids':len(d['unresolved_route_edge_counts']),'event_targets':len(d['event_targets']),'edge_states':dict(__import__('collections').Counter(x['state'] for x in d['edge_candidates'].values()))}
        model.require(total==816,'protected catalog total differs: '+str(total)); return result
    mig=check('migration_readiness',remap)
    def reproducible():
        files={};
        for k,r in regions.items():
            raw=model.load(out/k/'raw.json'); relevant={w['id'] for w in raw['ways']}; changes=[x for x in overrides['changes'] if str(x['way_id']) in relevant]; data=model.canonicalize(raw,r,receipt['sha256'],{'schema_version':1,'changes':changes}); data['crs']['projected_model']=projection[k]; model.require(model.digest(data)==model.sha(out/k/'canonical.json'),'canonical repeat mismatch '+k)
            for name in ('raw.json','canonical.json','migration.json'): files[k+'/'+name]=model.sha(out/k/name)
        model.require(model.sha(src)==receipt['sha256'],'raw PBF changed')
        files['raw_receipt.json']=model.sha(out/'raw_receipt.json')
        manifest={'schema_version':1,'revision':revision,'source':receipt,'terrain':terrain,'inputs':inputs,'files':files,'scope':'SOURCE_INTENT_NOT_NATIVE_NETWORK','native_network_hash':None,'scene_hash':None}
        if terrain is None: raise sources.BlockedData('terrain source not verified')
        f=out/'manifest.json'
        if f.exists(): model.require(model.sha(f)==model.digest(manifest),'immutable manifest mismatch')
        elif a.mode=='build': model.save(f,manifest)
        else: raise sources.BlockedData('manifest missing')
        index=setup/'Data/Manifests'/(revision+'.json')
        if index.exists(): model.require(model.sha(index)==model.sha(f),'manifest index mismatch')
        elif a.mode=='build': model.save(index,manifest)
        else: raise sources.BlockedData('manifest index missing')
        return {'manifest':str(f),'sha256':model.sha(f),'revision':revision,'files':len(files),'repeat':'canonical regenerated from hash-verified extracted raw (not second national scan)'}
    if mig is not None: check('reproducibility',reproducible)
    else: blocked(['reproducibility'],'migration failed')
    return 0 if all(x['status']=='PASS' for x in checks.values()) else 1

if __name__=='__main__': sys.exit(main())
