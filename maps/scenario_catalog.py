"""Generate logical catalogs without changing any G0 data file or path."""
from maps.registry import catalog,scenario_catalog,MAPS,EVENTS
from maps.canonical import model
def documents(workspace):
    return build_documents(scenario_catalog(workspace),catalog(workspace))
def build_documents(c,pins):
    return {
       "scenarios/catalog.json":{"schema_version":1,"map_catalog":"config/maps/catalog.json",
           "demand_catalog":"scenarios/demand/catalog.json","event_catalog":"scenarios/events/catalog.json",
           "preset_catalog":"scenarios/presets/catalog.json","protected_file_count":174,"support":c["support"]},
       "scenarios/demand/catalog.json":{"schema_version":1,"maps":c["demand"]},
       "scenarios/events/catalog.json":{"schema_version":1,"cases":{k:{"map_key":EVENTS[k],"artifacts":v} for k,v in c["events"].items()}},
       "scenarios/presets/catalog.json":{"schema_version":1,"maps":{k:{"package":pins["maps"][k]["package"],
          "artifacts":c["packages"][k],"demand_key":k,"event_cases":[e for e,v in EVENTS.items() if v==k],
          "native_remap_status":"pending"} for k in MAPS}}
    }
def verify(workspace):
    expected=documents(workspace)
    for path,doc in expected.items():
        if model.load(workspace/path)!=doc:raise ValueError("scenario registry mismatch: "+path)
    return {"catalog_files":len(expected),"protected_scenarios":174}
