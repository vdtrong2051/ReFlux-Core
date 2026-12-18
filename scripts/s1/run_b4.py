"""B4 execution entry point. Use --help; never applies historical payloads."""
from pathlib import Path
import argparse,json,sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from maps.execution import driver
from maps.execution.identity import DEPENDENCIES,graph
from maps.execution.contract import contract,evaluate
from maps.execution.artifacts import verify,sha,read,save


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--setup',type=Path,default=ROOT.parent/'_setup_ReFlux')
    commands=p.add_subparsers(dest='command',required=True)
    build=commands.add_parser('execute');build.add_argument('--map',choices=('m01','m02','m03','m04'),required=True);build.add_argument('--stage',choices=tuple(DEPENDENCIES),required=True);build.add_argument('--run',type=Path,required=True)
    build.add_argument('--native-input',type=Path,help='explicit revision/manifest_sha256 JSON pin for geometry-only adoption')
    r=commands.add_parser('resume');r.add_argument('--checkpoint',type=Path,required=True)
    v=commands.add_parser('verify');v.add_argument('--artifact',type=Path,required=True)
    commands.add_parser('graph');commands.add_parser('contract');commands.add_parser('migrate')
    acceptance=commands.add_parser('acceptance');acceptance.add_argument('--results',type=Path,required=True);acceptance.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv)
    if a.command=='execute':result=driver.execute(ROOT,a.setup,a.map,a.stage,a.run,native_input=a.native_input)
    elif a.command=='resume':result=driver.resume(a.checkpoint)
    elif a.command=='verify':
        result=verify(a.artifact) if (a.artifact/'receipt.json').is_file() else driver.manifest(a.setup,{'revision':a.artifact.name,'manifest_sha256':sha(a.artifact/'manifest.json')})[1]
    elif a.command=='graph':result=graph()
    elif a.command=='contract':result=contract()
    elif a.command=='acceptance':
        result=evaluate(read(a.results));save(a.output,result)
        if not result['core_accepted']:return 1
    else:result=driver.migration(ROOT,a.setup/'Data/Execution/migrations/scenario-layout-st-a.json')
    if result is not None:print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
