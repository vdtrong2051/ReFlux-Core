import unittest
from shared.geospatial.route_guard import RouteGuard


class RestrictionTests(unittest.TestCase):
    def setUp(self):
        # a->b->c is prohibited via-way history; b->c itself remains legal.
        self.graph={'edges':{},'adjacency':{'a':['b','d'],'b':['c'],'d':['c'],'c':[]},
                    'rules':[{'start':'a','heading':'forward','sequence':[['n1','b'],['n2','c']],'final_heading':'forward'}]}
        for name,to in [('a','n1'),('b','n2'),('c','n3'),('d','n2')]:
            self.graph['edges'][name]={'segment':name,'heading':'forward','to':to,'classes':['passenger'], 'length':10,'speed':10}
        self.guard=RouteGuard(self.graph)

    def test_via_way_negative_and_terminal_pair_positive(self):
        self.assertFalse(self.guard.legal('passenger',['a','b','c']))
        self.assertTrue(self.guard.legal('passenger',['b','c']))

    def test_reroute_uses_history_and_legal_detour(self):
        self.assertEqual(self.guard.path('passenger',['a'],'c'),['a','d','c'])
        self.assertIsNone(self.guard.path('passenger',['a','b'],'c'))

    def test_dynamic_closure_cannot_force_prohibited_route(self):
        self.assertIsNone(self.guard.path('passenger',['a'],'c',{'d'}))

    def test_permission_negative(self):
        self.assertFalse(self.guard.legal('motorcycle',['a','d','c']))
        self.assertIsNone(self.guard.path('motorcycle',['a'],'c'))

    def test_disconnected_route_negative(self):
        self.assertFalse(self.guard.legal('passenger',['a','c']))

if __name__=='__main__':unittest.main()
