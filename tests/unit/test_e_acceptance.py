import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from verify_e_stability import p95,validate_report

def report():
    return {'ticks':1800,'duration_s':180,'windows':[{'tick':n,'mean_speed_mps':4,'moving_fraction':.8,'step_p95_ms':70} for n in (600,1200,1800)],'minimum_count':1000,'maximum_count':1000,'ack_p95_ms':50,'decision_p95_ms':100,'checks':['normal','duplicate','conflict','authority','expiry','manual_fallback','heartbeat_loss','reconciliation','periodic_control','reset','sqlite','shutdown'],'old_run':'old','new_run':'new','adapters':[{'exit':0,'forced':False,'closed':True} for _ in range(2)],'fixture_before':{'net':'same'},'fixture_after':{'net':'same'}}
class GateTests(unittest.TestCase):
    def test_pass(self):validate_report(report())
    def test_duration(self):
        r=report();r['duration_s']=177
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_load(self):
        r=report();r['minimum_count']=999
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_motion(self):
        r=report();r['windows'][1]['moving_fraction']=.49
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_latency(self):
        r=report();r['ack_p95_ms']=251
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_scenario(self):
        r=report();r['checks'].remove('reset')
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_shutdown(self):
        r=report();r['adapters'][1]['forced']=True
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_fixture(self):
        r=report();r['fixture_after']={'net':'altered'}
        with self.assertRaises(RuntimeError):validate_report(r)
    def test_percentile(self):
        self.assertEqual(p95(list(range(1,101))),95)
        for x in ([],[-1],[float('nan')]):
            with self.subTest(x=x),self.assertRaises(RuntimeError):p95(x)
