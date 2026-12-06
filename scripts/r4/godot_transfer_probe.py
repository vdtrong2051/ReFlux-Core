"""Native Godot/WebSocket paging proof, callable by the integrated R4 runner.

Exercises the production decoder and ACK function with no override; this is a
transport probe, not a substitute for render/owner performance acceptance.
"""
import asyncio
import json
from pathlib import Path
import subprocess
import time
from shared.contracts.map_transfer import send_owner_payload,validate_payload
from shared.contracts.observer_v1 import decode


SCRIPT = '''extends SceneTree
var harness: Control
var socket:=WebSocketPeer.new()
var started: int=0
var pages: int=0
var completed: bool=false
func _init() -> void:
    harness=load("res://ui/workspace.gd").new()
    harness.peer=socket
    socket.inbound_buffer_size=8388608
    var url: String=OS.get_environment("REFLUX_TRANSFER_PROBE_URL")
    started=Time.get_ticks_msec()
    if socket.connect_to_url(url)!=OK:quit(1)
func _process(_dt: float) -> bool:
    socket.poll()
    if Time.get_ticks_msec()-started>90000:
        print("GODOT_TRANSFER_TIMEOUT");quit(1);return false
    if socket.get_ready_state()!=WebSocketPeer.STATE_OPEN:return false
    while socket.get_available_packet_count()>0:
        var packet: Variant=JSON.parse_string(socket.get_packet().get_string_from_utf8())
        if not packet is Dictionary:print("GODOT_TRANSFER_BAD_JSON");quit(1);return false
        if packet.get("kind")=="probe_finished":
            print("GODOT_TRANSFER_PASS ",JSON.stringify({"pages":pages,"elapsed_ms":Time.get_ticks_msec()-started,"parts_released":harness.map_parts.is_empty(),"completed":completed}))
            harness.free();quit(0);return false
        var result: Variant=harness.accept_map_page(packet)
        if packet.get("kind")=="map_page":pages+=1
        if result is Dictionary:
            completed=true
            if not harness.map_parts.is_empty():print("GODOT_TRANSFER_MEMORY_NOT_RELEASED");quit(1)
        if not harness.test_error.is_empty():quit(1);return false
    return false
'''


async def check(data,project,godot,out):
    from websockets.asyncio.server import serve
    import os
    project=Path(project);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    (project/'transfer_probe.gd').write_text(SCRIPT,encoding='utf-8')
    result={'status':'FAIL','payload_bytes':validate_payload(data),'ack_index_types':[],
            'scope':'REAL_GODOT_WEBSOCKET_PRODUCTION_DECODER_AND_ACK_NO_OVERRIDE_NOT_RENDER_BENCHMARK'}
    complete=asyncio.get_running_loop().create_future();proc=None;begin=time.monotonic()
    class TrackedSocket:
        def __init__(self,socket):self.socket=socket
        async def send(self,raw):return await self.socket.send(raw)
        async def recv(self):
            raw=await self.socket.recv();ack=decode(raw)
            result['ack_index_types'].append(type(ack.get('index')).__name__)
            return raw
    async def handler(ws):
        try:
            start=time.monotonic();await send_owner_payload(TrackedSocket(ws),data)
            result['transfer_seconds']=time.monotonic()-start
            await ws.send(json.dumps({'kind':'probe_finished'}));complete.set_result(True)
            # Keep the peer open until Godot consumes the completion marker;
            # immediate close can move WebSocketPeer to CLOSING before polling.
            await ws.wait_closed()
        except BaseException as exc:
            if not complete.done():complete.set_exception(exc)
    try:
        async with serve(handler,'127.0.0.1',0,max_size=16384,compression=None) as server:
            port=server.sockets[0].getsockname()[1]
            env={**os.environ,'REFLUX_TRANSFER_PROBE_URL':f'ws://127.0.0.1:{port}'}
            with (out/'godot.log').open('w',encoding='utf-8') as log:
                proc=subprocess.Popen([str(godot),'--headless','--path',str(project),'--script','res://transfer_probe.gd'],
                    env=env,stdout=log,stderr=subprocess.STDOUT)
                await asyncio.wait_for(complete,90)
                code=await asyncio.wait_for(asyncio.to_thread(proc.wait),15)
            text=(out/'godot.log').read_text(encoding='utf-8',errors='replace')
            result.update(exit_code=code,status='TECHNICAL_PASS' if code==0 and 'GODOT_TRANSFER_PASS' in text and
                all(t=='int' for t in result['ack_index_types']) and result['ack_index_types'] else 'FAIL')
    except Exception as exc:
        result['error']=repr(exc)
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
            result['forced_shutdown']=True;result['status']='FAIL'
        result['elapsed_s']=time.monotonic()-begin
        (out/'RESULT.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return result
