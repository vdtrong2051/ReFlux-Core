import unittest

from core.graphs.coordination import project_route, reduce_network, route


class CoordinationTests(unittest.TestCase):
    def test_runtime_rejects_wrong_edge_endpoints_and_illegal_turns(self):
        from core.simulation.native_session import validate_coordination

        edges = {"a": {"from": "1", "to": "2"}, "b": {"from": "2", "to": "3"}}
        net = {"normal": edges}
        classes = {"passenger": {"a": {"b"}, "b": set()}}
        graph = dict(edges=edges.copy(), local_edges={}, route_policy={},
                     successors={"passenger": {"a": ["b"], "b": []}})
        validate_coordination(graph, net, classes, {})
        graph["edges"]["a"] = edges["b"]
        with self.assertRaisesRegex(ValueError, "endpoints"):
            validate_coordination(graph, net, classes, {})
        graph["edges"]["a"] = edges["a"]
        graph["successors"]["passenger"]["b"].append("a")
        with self.assertRaisesRegex(ValueError, "turns"):
            validate_coordination(graph, net, classes, {})

    def test_terminal_service_removed_but_connecting_service_retained(self):
        ends={'in':('a','b'),'out':('c','d'),'shortcut':('b','c'),'alley':('b','x')}
        graph={'in':{'shortcut','alley'},'out':set(),'shortcut':{'out'},'alley':set()}
        levels, graphs, removed=reduce_network(ends,{'in':1,'out':2,'shortcut':4,'alley':4},
                                               {'passenger':graph},set(),{'rules':[]})
        self.assertEqual(removed,{'alley':'b'})
        self.assertEqual(levels['shortcut'],3)
        self.assertEqual(route(graphs['passenger'],{'rules':[]},'passenger','in','out'),['in','shortcut','out'])
        self.assertIsNone(route(graphs['passenger'],{'rules':[]},'passenger','out','in'))
        spans=project_route(['in','alley'],graphs['passenger'])
        self.assertEqual([part['scope'] for part in spans],['coordination','local'])
        self.assertEqual([e for part in spans for e in part['edges']],['in','alley'])

    def test_terminal_loop_retained_when_it_supplies_a_legal_return(self):
        ends={'in':('a','b'),'out':('b','c'),'enter':('b','x'),'exit':('x','b')}
        graph={'in':{'enter'},'enter':{'exit'},'exit':{'out'},'out':set()}
        _, graphs, removed=reduce_network(ends,{'in':1,'out':2,'enter':4,'exit':4},
                                         {'passenger':graph},set(),{'rules':[]})
        self.assertEqual(removed,{})
        self.assertNotIn('out',graphs['passenger']['in'])
        self.assertEqual(route(graphs['passenger'],{'rules':[]},'passenger','in','out'),['in','enter','exit','out'])

    def test_via_way_restriction_checks_history_and_vehicle_class(self):
        graph={'entry':{'via1','side'},'via1':{'via2'},'via2':{'exit'},
               'side':{'alt'},'alt':{'exit'},'exit':set()}
        policy={'rules':[{'classes':['truck'],'from_edges':['entry'],
                          'via_edge_groups':[['via1','via2']],'to_edges':['exit']}]}
        self.assertEqual(route(graph,policy,'truck','entry','exit'),['entry','side','alt','exit'])
        self.assertIsNone(route(graph,policy,'truck','entry','exit',{'side'}))
        self.assertEqual(route(graph,policy,'truck','via1','exit'),['via1','via2','exit'])
        self.assertEqual(route(graph,policy,'passenger','entry','exit',{'side'}),['entry','via1','via2','exit'])
