import argparse, sys, unittest
from pathlib import Path
from c6_checks import ROOT,require,write

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',required=True,type=Path);a=p.parse_args();out=a.output.resolve();require(not out.is_relative_to(ROOT),'external output required');out.mkdir(parents=True,exist_ok=False)
    suite=unittest.defaultTestLoader.discover(str(ROOT/'tests/unit'),pattern='test_c6_*.py');r=unittest.TextTestRunner(verbosity=2).run(suite);ok=r.wasSuccessful() and r.testsRun==22 and not r.skipped
    write(out/'unit_report.json',{'status':'PASS' if ok else 'FAIL','tests':r.testsRun,'failures':len(r.failures)+len(r.errors),'skipped':len(r.skipped)});return 0 if ok else 1
if __name__=='__main__':sys.exit(main())
