"""Loopback transport integration; no SUMO or physical device commands."""
import asyncio
import unittest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from shared.contracts.map_transfer import MapAssembler, send_owner_payload
from shared.contracts.observer_v1 import MAX_BYTES, decode, digest, encode_wire
from simulator_ui.observer import Observer
from cc_backend.telemetry import ReadModel


class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_page_window_live_socket(self):
        data={'kind':'map','label':'Đà Nẵng','payload':'x'*(MAX_BYTES+1)}
        done=asyncio.get_running_loop().create_future()
        async def handler(ws):
            try:
                await send_owner_payload(ws,data)
                done.set_result(True)
            except BaseException as exc:
                done.set_exception(exc)
        async with serve(handler,'127.0.0.1',0,max_size=16384,compression=None) as server:
            port=server.sockets[0].getsockname()[1]
            async with connect(f'ws://127.0.0.1:{port}',max_size=MAX_BYTES,compression=None,proxy=None) as ws:
                assembler=MapAssembler();out=None;pages=0
                while out is None:
                    raw=await asyncio.wait_for(ws.recv(),5);p=decode(raw)
                    out=assembler.accept(raw);pages+=1
                    await ws.send(encode_wire(dict(schema_version=1,kind='map_page_ack',transfer_id=p['transfer_id'],index=p['index'])))
                self.assertEqual(out,data);self.assertEqual(pages,9)
                await asyncio.wait_for(done,5)

    async def test_observer_large_map_reaches_read_model(self):
        canonical={'schema_version':1,'map_id':'r4-test','revision':'r4','lanes':[{'lane_id':'a'}],
                   'payload':'x'*(MAX_BYTES+1)}
        m=dict(schema_version=1,kind='observer_map',session_id='paging-live',map_id='r4-test',
               map_revision='r4',map_hash=digest(canonical),geometry_hash='a'*64,canonical=canonical,signal_heads=[])
        o=Observer();o.map=m;o.latest=dict(schema_version=1,kind='observation',session_id=m['session_id'],seq=0,
            status='NEW',scenario='paging',run_id=None,tick=None,frame=None,
            **{k:m[k] for k in ('map_id','map_revision','map_hash','geometry_hash')})
        model=ReadModel();model.connect();assembler=MapAssembler()
        async with o.listen(0) as port:
            async with connect(f'ws://127.0.0.1:{port}/observe/v1',max_size=MAX_BYTES,compression=None,proxy=None) as ws:
                for _ in range(12):
                    raw=await asyncio.wait_for(ws.recv(),5);message=assembler.accept(raw)
                    if message is not None:model.accept(message)
                    if model.map is not None:break
        self.assertEqual(model.map['map_hash'],m['map_hash'])
        self.assertEqual(model.map['canonical'],canonical)
        self.assertEqual(o.clients,0)


if __name__=='__main__':unittest.main()
