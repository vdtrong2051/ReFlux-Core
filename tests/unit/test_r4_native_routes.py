"""Restriction history and owner mutation semantic tests, independent of map actuals."""
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from shared.geospatial.route_guard import RouteGuard
from traffic_engine.sumo_adapter import SumoAdapter


def fixture():
    graph={'edges':{},'adjacency':{'a':['b'],'b':['c','d'],'d':['c'],'c':[]},
           'rules':[{'start':'A','heading':'f','sequence':[['n1','B'],['n2','C']],'final_heading':'f'}]}
    for k,segment,node in [('a','A','n1'),('b','B','n2'),('c','C','n3'),('d','D','n4')]:
        graph['edges'][k]={'segment':segment,'to':node,'heading':'f','length':10,'speed':10,'classes':['passenger']}
    native={k:ET.fromstring(f'<edge id="{k}"><lane id="{k}_0" index="0"/></edge>') for k in graph['edges']}
    pairs={(a,b):[(native[a][0],native[b][0],ET.Element('connection'))] for a,bs in graph['adjacency'].items() for b in bs}
    return graph,native,pairs


class Vehicle:
    def __init__(self):self.route=['a','b','d','c'];self.index=1;self.writes=0
    def getRoute(self,id):return tuple(self.route)
    def getRouteIndex(self,id):return self.index
    def getVehicleClass(self,id):return 'passenger'
    def getRoadID(self,id):return self.route[self.index]
    def setRoute(self,id,route):self.route=list(route);self.index=0;self.writes+=1


class RetainingVehicle(Vehicle):
    def setRoute(self,id,route):self.route=self.route[:self.index]+list(route);self.writes+=1


class Lane:
    def __init__(self):self.denied={};self.reads=0
    def getAllowed(self,id):self.reads+=1;return ()
    def getDisallowed(self,id):self.reads+=1;return self.denied.get(id,())


class Tests(unittest.TestCase):
    def setUp(self):
        self.graph,self.edges,self.pairs=fixture();self.guard=RouteGuard(self.graph)
        self.vehicle=Vehicle();self.lane=Lane();self.adapter=SumoAdapter(NS(map_revision='r4',config_file=Path('scenario/simulation.sumocfg')),None,'unused.log')
        self.adapter.conn=NS(vehicle=self.vehicle,lane=self.lane)
        meta={'files':{'source_graph.json':'g','network.net.xml':'n'}}
        self.verify=patch('geometry_pipeline.r4_packages.verify',return_value=(meta,None));self.verify.start();self.addCleanup(self.verify.stop)
        self.context=patch('geometry_pipeline.r4_packages.route_context',return_value=(self.graph,self.guard,self.edges,self.pairs));self.context.start();self.addCleanup(self.context.stop)

    def test_via_history_restriction_and_reroute(self):
        self.assertFalse(self.guard.legal('passenger',['a','b','c']))
        self.assertTrue(self.guard.legal('passenger',['b','c']))
        self.assertEqual(self.guard.path('passenger',['a','b'],'c'),['b','d','c'])

    def test_repeated_mutation_keeps_driven_prefix(self):
        self.adapter.set_route_guarded('v',['b','d','c'])
        with self.assertRaisesRegex(ValueError,'history'):self.adapter.set_route_guarded('v',['b','c'])
        self.assertEqual(self.vehicle.writes,1)
        self.assertEqual(self.vehicle.route,['b','d','c'])

    def test_guarded_reroute_keeps_prefix(self):
        self.adapter.set_route_guarded('v',['b','d','c'])
        self.assertEqual(self.adapter.reroute_guarded('v'),['b','d','c'])

    def test_native_retained_prefix_readback_and_history(self):
        v=RetainingVehicle();self.adapter.conn.vehicle=v
        self.assertEqual(self.adapter.set_route_guarded('v',['b','d','c']),['b','d','c'])
        self.assertEqual(v.route,['a','b','d','c'])
        self.assertEqual(self.adapter._guarded_route_history('v')[2],['a'])
        with self.assertRaisesRegex(ValueError,'history'):self.adapter.set_route_guarded('v',['b','c'])
        self.assertEqual(v.writes,1)

    def test_live_closure_rejects_without_native_mutation(self):
        self.lane.denied['d_0']=('passenger',)
        with self.assertRaisesRegex(ValueError,'permissions'):self.adapter.set_route_guarded('v',['b','d','c'])
        self.assertEqual(self.vehicle.writes,0)
        with self.assertRaisesRegex(ValueError,'no legal'):self.adapter.reroute_guarded('v')
        self.assertEqual(self.vehicle.writes,0)

    def test_connection_permissions(self):
        self.pairs['b','d'][0][2].set('disallow','passenger')
        with self.assertRaisesRegex(ValueError,'movement'):self.adapter.set_route_guarded('v',['b','d','c'])
        self.assertEqual(self.vehicle.writes,0)

    def test_internal_lane_permissions(self):
        self.pairs['b','d'][0][2].set('via','native_internal')
        self.lane.denied['native_internal']=('passenger',)
        with self.assertRaisesRegex(ValueError,'movement'):self.adapter.set_route_guarded('v',['b','d','c'])
        self.assertEqual(self.vehicle.writes,0)

    def test_unguarded_change_rejected(self):
        self.adapter.set_route_guarded('v',['b','d','c']);self.vehicle.route=['b','c']
        with self.assertRaisesRegex(ValueError,'outside guarded'):self.adapter.reroute_guarded('v')

    def test_search_live_predicates_and_unknown_destination(self):
        self.assertIsNone(self.guard.path('passenger',['a','b'],'unknown'))
        self.assertIsNone(self.guard.path('passenger',['a','b'],'c',edge_allowed=lambda k:k!='d'))
        self.assertIsNone(self.guard.path('passenger',['a','b'],'c',movement_allowed=lambda a,b:(a,b)!=('b','d')))
        self.assertIsNone(self.guard.path('truck',['a','b'],'c'))


if __name__=='__main__':unittest.main()
