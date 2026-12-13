"""Dependency-free source restriction history, including multi-edge via ways."""
from collections import defaultdict
import heapq
from itertools import count


class RouteGuard:
    def __init__(self, graph):
        self.graph = graph
        self.patterns = []
        self.starts = defaultdict(list)
        for rule in graph['rules']:
            current = rule['start']
            pattern = []
            for i, (connector, segment) in enumerate(rule['sequence']):
                pattern.append((current, rule['heading'] if i == 0 else None,
                                connector, segment,
                                rule['final_heading'] if i == len(rule['sequence'])-1 else None))
                current = segment
            if pattern:
                self.starts[pattern[0][0]].append(len(self.patterns))
                self.patterns.append(pattern)

    def advance(self, active, left, right):
        edges=self.graph['edges'];a,b=edges[left],edges[right]
        if right not in self.graph['adjacency'].get(left,()):return None
        if a['segment']==b['segment'] and a['heading']==b['heading']:return active
        transition=(a['segment'],a['heading'],a['to'],b['segment'],b['heading'])
        following=[]
        for index,position in list(active)+[(i,0) for i in self.starts.get(transition[0],())]:
            pattern=self.patterns[index]
            if all(x is None or x==y for x,y in zip(pattern[position],transition)):
                if position+1==len(pattern):return None
                following.append((index,position+1))
        return tuple(sorted(set(following)))

    def state(self, vehicle_class, path):
        edges = self.graph['edges']
        if not path or any(k not in edges or vehicle_class not in edges[k]['classes'] for k in path):
            return None
        active = ()
        for left, right in zip(path, path[1:]):
            active=self.advance(active,left,right)
            if active is None:return None
        return active

    def legal(self,vehicle_class,path):
        return self.state(vehicle_class,path) is not None

    def path(self,vehicle_class,history,destination,blocked=frozenset(),*,edge_allowed=None,movement_allowed=None):
        """Dijkstra over (edge, restriction history), retaining driven via ways."""
        active=self.state(vehicle_class,history)
        if active is None or not history or destination not in self.graph['edges']:return None
        edges=self.graph['edges'];start=(history[-1],active);serial=count()
        heap=[(0,next(serial),start)];cost={start:0};parent={}
        while heap:
            distance,_,node=heapq.heappop(heap)
            if distance!=cost[node]:continue
            edge,state=node
            if edge==destination:
                result=[edge]
                while node in parent:node=parent[node];result.append(node[0])
                return list(reversed(result))
            for successor in self.graph['adjacency'].get(edge,()):
                if successor in blocked or vehicle_class not in edges[successor]['classes']:continue
                if edge_allowed is not None and not edge_allowed(successor):continue
                if movement_allowed is not None and not movement_allowed(edge,successor):continue
                updated=self.advance(state,edge,successor)
                if updated is None:continue
                new=(successor,updated);value=distance+edges[successor]['length']/max(.1,edges[successor]['speed'])
                if value<cost.get(new,float('inf')):
                    cost[new]=value;parent[new]=node;heapq.heappush(heap,(value,next(serial),new))
        return None
