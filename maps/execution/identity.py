"""Explicit stage dependency graph; fingerprints exclude unrelated packages."""
from pathlib import Path
import ast
from .artifacts import digest,sha

DEPENDENCIES={
 'source_model':[], 'osm_materialization':['source_model'], 'native_import':['osm_materialization'],
 'native_compilation':['native_import'], 'structure_recovery':['native_compilation'],
 'native_geometry':['structure_recovery'], 'carriageways':['native_geometry'],
 'junction_domains':['carriageways'], 'semantic_domains':['junction_domains'],
 'road_surface':['semantic_domains'], 'road_details':['road_surface'],
 'terrain':['road_surface'], 'environment':['road_surface','terrain','road_details'],
 'scene_manifest':['road_surface','road_details','terrain','environment'],
 'camera_qa':['scene_manifest'], 'scenario_remap':['native_geometry'],
 'simulation':['native_geometry','scenario_remap']}

# Imported geometry modules retain their own algorithms; this only selects
# implementation inputs to the stage that actually executes them.
RECIPES={
 'source_model':{'maps/road_model/source_model.py':None,'maps/road_model/alignment.py':None,'maps/road_model/topology.py':None,'maps/road_model/surfaces.py':None,'maps/road_model/ports.py':None,'maps/road_model/validation.py':None,'maps/road_model/native_adapter.py':['project_lane_corrections','native_widths']},
 'osm_materialization':{'maps/native_compiler/compiler.py':None,'maps/road_model/source_model.py':['materialize_osm']},
 'native_import':{'maps/native_compiler/pipeline.py':['import_build']},
 'native_compilation':{'maps/native_compiler/pipeline.py':['compile_build'],'maps/native_compiler/native.py':['correct_plain','validate_corrected','read_net','preview_svg'],'maps/native_compiler/historical.py':None,'maps/road_model/native_adapter.py':None},
 'structure_recovery':{'maps/native_compiler/structure_profile.py':None,'maps/native_compiler/structure_candidate.py':['prepare','compile_candidate','geometry_only_candidate','connector_patch','probe_routes'],'maps/road_model/junction_patch.py':None,'maps/execution/snapshot.py':None},
 'native_geometry':{'maps/native_compiler/pipeline.py':['export_build'],'maps/native_compiler/native.py':['geometry_export','mapping','via_way_policy'],'maps/urban_scene/structure_scene.py':['registry']},
 'carriageways':{'maps/road_model/network_surface.py':['_initialize','_carriageways']},
 'junction_domains':{'maps/road_model/network_surface.py':['_junctions','points','flat','movement_envelope'],'maps/road_model/junction_patch.py':None,'maps/road_model/continuous_surface.py':None},
 'semantic_domains':{'maps/road_model/network_surface.py':['_rings','solve_ring_domain'],'maps/road_model/port_surface.py':None},
 'road_surface':{'maps/urban_scene/build.py':['build_model_road_surface'],'maps/road_model/network_surface.py':['triangles','partition_tiles','plane_triangles','sweep_grade']},
 'road_details':{'maps/urban_scene/build.py':['build_model_road_details','quad_line'],'maps/urban_scene/structure_scene.py':None},
 'terrain':{'maps/urban_scene/build.py':['build_terrain','Terrain']},
 'environment':{'maps/urban_scene/build.py':['build_environment','feature_kind','height','drape','assemble_rings']},
 'scene_manifest':{'maps/urban_scene/reconstruct.py':['publish_scene']},
 'camera_qa':{'apps/urban-simulator/frontend/scripts/qa-map-preview.mjs':None,'apps/urban-simulator/frontend/public/map-preview/viewer.js':None},
 'scenario_remap':{'maps/native_compiler/scenario_remap.py':None,
                   'maps/native_compiler/native.py':['LaneAccess','classes_for_connection','permitted']},
 'simulation':{'core/simulation/native_session.py':None,'core/simulation/native_scenario.py':None}}

# Shared executable helpers are declared at each actual consumer boundary.
# Editing QA/publication helpers cannot invalidate materialization or native.
for _stage in ('road_surface','road_details','terrain','environment'):
    RECIPES[_stage]['maps/urban_scene/mesh.py']=None
    RECIPES[_stage].setdefault('maps/urban_scene/build.py',[]).append('Reference')
RECIPES['road_surface']['maps/urban_scene/surface.py']=None
RECIPES['road_details']['maps/urban_scene/surface.py']=None
RECIPES['scene_manifest']['maps/urban_scene/pipeline.py']=['assets','check_tile']
RECIPES['scene_manifest']['maps/geometry/finishing.py']=['verify','Index','Repair']
RECIPES['scene_replay']={'maps/urban_scene/replay.py':None,'maps/urban_scene/build.py':['Reference'],'maps/urban_scene/mesh.py':None}
RECIPES['native_geometry']['maps/native_compiler/structure_candidate.py']=['export']
RECIPES['native_smoke']={'maps/native_compiler/pipeline.py':['smoke_build','write_smoke_config','run_native'],
                         'maps/native_compiler/structure_candidate.py':['smoke'],
                         'maps/native_compiler/native.py':['write_routes','verify_smoke','require_legal_route']}
RECIPES['native_adoption']={
    'maps/native_compiler/local_repair.py':None,
    'maps/road_model/native_adapter.py':['repair_native_offsets','forward_ring_connector'],
    'maps/native_compiler/native.py':['read_net','shape','verify_smoke','permission_mask'],
    'maps/native_compiler/structure_candidate.py':['semantic_regression'],
    'maps/native_compiler/pipeline.py':['run_native','binary'],
    'maps/native_compiler/compiler.py':['need'],
    'maps/execution/artifacts.py':['encoded','save','files']}
# Snapshot schema and restoration code affect the bytes and meaning of cached
# domains/surfaces. Keep them scoped to their actual consumers.
for _stage in ('carriageways','junction_domains','semantic_domains'):
    RECIPES[_stage]['maps/execution/scene.py']=['physical_state','restore_physical']
    RECIPES[_stage]['maps/road_model/alignment.py']=['norm']
RECIPES['road_surface']['maps/execution/scene.py']=['save_context','load_context']
RECIPES['road_details']['maps/execution/scene.py']=['load_context']
for _stage in ('carriageways','junction_domains','semantic_domains','road_surface','road_details','native_geometry','scene_manifest'):
    RECIPES[_stage]['maps/canonical/model.py']=['encoded','save','digest']

def implementation(root,stage):
    result={}
    for name,selected in RECIPES[stage].items():
        path=Path(root)/name
        if selected is None:result[name]=sha(path);continue
        tree=ast.parse(path.read_text(encoding='utf-8-sig'));defs={n.name:n for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
        pending=list(selected);seen=set();nodes=[]
        while pending:
            name_in=pending.pop()
            if name_in in seen:continue
            if name_in not in defs:raise ValueError('missing stage implementation: '+name+':'+name_in)
            seen.add(name_in);node=defs[name_in];nodes.append(ast.dump(node,include_attributes=False))
            pending.extend(n.id for n in ast.walk(node) if isinstance(n,ast.Name) and n.id in defs and n.id not in seen)
            pending.extend(n.attr for n in ast.walk(node) if isinstance(n,ast.Attribute) and n.attr in defs and n.attr not in seen)
        constants=[ast.dump(n,include_attributes=False) for n in tree.body if isinstance(n,(ast.Assign,ast.AnnAssign,ast.Import,ast.ImportFrom))]
        result[name]=digest({'definitions':sorted(nodes),'globals':constants})
    return result

def identity(root,stage,artifacts=None,tools=None,parameters=None,implementation_override=None):
    return {'stage':stage,'implementation':implementation(root,stage) if implementation_override is None else implementation_override,'artifacts':artifacts or {},'tools':tools or {},'parameters':parameters or {}}

def graph():return {'schema':1,'stages':{k:{'dependencies':v,'implementation':RECIPES[k]} for k,v in DEPENDENCIES.items()}}
