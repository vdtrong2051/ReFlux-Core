"""Preserve admitted traffic semantics during local native geometry repair."""
import copy,json,tempfile,unittest,xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
from shapely.geometry import LineString,Point
from maps.native_compiler import native,structure_candidate
from maps.native_compiler.local_repair import repair_rings,write_network


class NativeAdoptionTests(unittest.TestCase):
    def test_runner_resume_rejects_changed_explicit_native_pin_before_repair(self):
        import sys
        from unittest.mock import patch
        from maps.execution import driver
        from maps.execution.artifacts import save,sha,read
        from maps.native_compiler import pipeline,local_repair
        from maps.road_model import native_adapter,source_model
        workspace=Path(__file__).parents[2]
        with tempfile.TemporaryDirectory() as td,patch.dict('os.environ',{}):
            setup=Path(td);cf=setup/'b1/m02/canonical.json';save(cf,{'map_key':'m02'})
            save(setup/'Environment/config/reflux.local.json',{'python':sys.executable,'sumo_home':td,'foundation_lock_sha256':sha(workspace/'locks/s1/requirements.lock.txt')})
            pin=setup/'pin.json';save(pin,{'revision':'admitted','manifest_sha256':'pinned'})
            def adopted(ws,sp,home,execution,key,pin_path,canonical,plan):
                def build(p):save(p/'native_geometry.json',{'map_key':key});return {}
                geometry,receipt=execution.store.run('native_geometry',read(pin_path),build)
                out=setup/'adopted';execution.store.bind(geometry,out/'geometry');return out,{}
            plan={'chains':1,'chains_pass':1,'directed_edges':1,'errors':[],'missing_segments':[],'rings':[]}
            with patch.object(pipeline,'b1_inputs',return_value=(setup/'b1',{},{})),patch.object(native_adapter,'project_lane_corrections',side_effect=lambda d:(d,[])),patch.object(source_model,'build_plan',return_value=plan),patch.object(local_repair,'build',side_effect=adopted) as repair:
                driver.execute(workspace,setup,'m02','native_geometry',setup/'run',pin)
                request=read(setup/'run/request.json');self.assertEqual(request['native_input_sha256'],sha(pin))
                save(pin,{'revision':'changed','manifest_sha256':'different'})
                with self.assertRaisesRegex(ValueError,'request differs'):driver.resume(setup/'run/checkpoint.json')
                self.assertEqual(repair.call_count,1)
    def test_native_xml_serialization_preserves_unicode_provenance(self):
        root=ET.Element('net',name='Đường Cầu Sông Hàn')
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'network.net.xml';write_network(path,root)
            self.assertEqual(ET.parse(path).getroot().get('name'),root.get('name'))
    def test_actual_ring_fold_repair_preserves_movement_tls_access_and_logical_lengths(self):
        row=json.loads((Path(__file__).parents[1]/'fixtures/ring_station_fold.json').read_text(encoding='utf8'))['cases'][0]
        points=np.array(row['shape']);root=ET.Element('net');ET.SubElement(root,'location',projParameter='EPSG:32649',netOffset='0,0')
        def edge(eid,shape):
            e=ET.SubElement(root,'edge',id=eid,**{'from':'u','to':'v'})
            ET.SubElement(e,'lane',id=eid+'_0',index='0',shape=' '.join(','.join(str(x) for x in p) for p in shape),length='123.45',width='3.2',speed='8',allow='passenger bus')
        edge('a',[points[0]-[1,1,0],points[0]]);edge('b',[points[-1],points[-1]+[1,1,0]]);edge(':j_0',points)
        ET.SubElement(root,'connection',**{'from':'a','to':'b','fromLane':'0','toLane':'0','via':':j_0_0','tl':'tls','linkIndex':'0'})
        ET.SubElement(root,'connection',**{'from':':j_0','to':'b','fromLane':'0','toLane':'0'})
        program=ET.SubElement(root,'tlLogic',id='tls',programID='0',type='static',offset='0');ET.SubElement(program,'phase',duration='30',state='G')
        old=native.read_net(copy.deepcopy(root));net=native.read_net(root)
        report={'rings':{'ring':{'axis_xy':row['axis']}},'connections':[{'ring':'ring','kind':'ring_arc','from':'a','to':'b','fromLane':'0','toLane':'0','from_width_m':row['width'],'to_width_m':row['width']}]}
        changes=repair_rings(net,report);self.assertEqual(len(changes),1)
        self.assertTrue(structure_candidate.semantic_regression(old,net)['unchanged'])
        for lane in net['lanes'].values():self.assertEqual(lane.get('length'),'123.45')
        q=np.array(native.shape(net['lanes'][':j_0_0'].get('shape')));np.testing.assert_allclose(q[[0,-1]],points[[0,-1]],atol=1e-6)
        axis=LineString(row['axis']);stations=[axis.project(Point(p[:2])) for p in q]
        steps=[(b-a+axis.length/2)%axis.length-axis.length/2 for a,b in zip(stations,stations[1:])]
        self.assertGreaterEqual(min(steps),-1e-5)


if __name__=='__main__':unittest.main()
