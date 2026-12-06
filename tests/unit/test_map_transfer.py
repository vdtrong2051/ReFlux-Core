import base64
import hashlib
import json
import unittest
import asyncio
from unittest.mock import patch
from shared.contracts.map_transfer import MapAssembler, encode_messages, validate_payload, send_owner_payload, PAGE_BYTES, MAX_TRANSFER_BYTES
from shared.contracts.observer_v1 import MAX_BYTES, decode, encode_wire


class Tests(unittest.TestCase):
    def run_immediate(self,coroutine):
        # Pure protocol test: the fake socket completes immediately. No Windows
        # event-loop/socket permissions are required for this unit-level proof.
        async def wait_for(awaitable,timeout):return await awaitable
        with patch('shared.contracts.map_transfer.asyncio.wait_for',wait_for):
            try:coroutine.send(None)
            except StopIteration:return
        self.fail('fake socket unexpectedly suspended')
    @classmethod
    def setUpClass(cls):
        cls.data={'kind':'observer_map','label':'Đà Nẵng','payload':'x'*(MAX_BYTES+1)}
        cls.pages=encode_messages(cls.data)

    def test_legacy_unchanged(self):
        obj={'kind':'state','status':'NEW'}
        self.assertEqual(encode_messages(obj),(encode_wire(obj),))
        self.assertEqual(MapAssembler().accept(encode_messages(obj)[0]),obj)

    def test_roundtrip_unicode_and_per_message_bound(self):
        assembler=MapAssembler();out=None
        for i,raw in enumerate(self.pages):
            self.assertLess(len(raw.encode()),MAX_BYTES)
            out=assembler.accept(raw)
            if i<len(self.pages)-1:self.assertIsNone(out)
        self.assertEqual(out,self.data)
        self.assertIsNone(assembler.meta)
        self.assertEqual(assembler.parts,[])

    def test_skip_first(self):
        with self.assertRaisesRegex(ValueError,'zero'):MapAssembler().accept(self.pages[1])

    def test_repeated_page_resets(self):
        a=MapAssembler();a.accept(self.pages[0])
        with self.assertRaisesRegex(ValueError,'sequence'):a.accept(self.pages[0])
        self.assertEqual(a.parts,[])
        self.assertIsNone(a.meta)

    def test_tampered_checksum(self):
        a=MapAssembler()
        p=decode(self.pages[0]);raw=base64.b64decode(p['payload']);p['payload']=base64.b64encode(b'z'+raw[1:]).decode()
        a.accept(encode_wire(p))
        for raw in self.pages[1:-1]:a.accept(raw)
        with self.assertRaisesRegex(ValueError,'checksum'):a.accept(self.pages[-1])

    def test_identity_drift(self):
        a=MapAssembler();a.accept(self.pages[0]);p=decode(self.pages[1]);p['transfer_id']='0'*64
        with self.assertRaisesRegex(ValueError,'sequence'):a.accept(encode_wire(p))

    def test_timeout(self):
        now=[0.];a=MapAssembler(lambda:now[0]);a.accept(self.pages[0]);now[0]=31.
        with self.assertRaisesRegex(ValueError,'timeout'):a.accept(self.pages[1])

    def test_total_limit_before_allocation(self):
        p=decode(self.pages[0]);p['total_bytes']=MAX_TRANSFER_BYTES+1
        with self.assertRaisesRegex(ValueError,'bounds'):MapAssembler().accept(encode_wire(p))

    def test_live_frame_cannot_page(self):
        with self.assertRaisesRegex(ValueError,'static maps'):encode_messages(dict(self.data,kind='render_snapshot'))

    def test_interleave_rejected(self):
        a=MapAssembler();a.accept(self.pages[0])
        with self.assertRaisesRegex(ValueError,'interleaved'):a.accept(encode_wire({'kind':'state'}))

    def test_invalid_base64_resets(self):
        p=decode(self.pages[0]);p['payload']='!'
        a=MapAssembler()
        with self.assertRaises(ValueError):a.accept(encode_wire(p))
        self.assertIsNone(a.meta)

    def test_owner_window_and_acknowledgement(self):
        class Socket:
            def __init__(inner):inner.pending=None;inner.received=0
            async def send(inner,raw):
                self.assertIsNone(inner.pending)
                inner.pending=decode(raw)
            async def recv(inner):
                p=inner.pending;inner.pending=None;inner.received+=1
                return encode_wire(dict(schema_version=1,kind='map_page_ack',transfer_id=p['transfer_id'],index=p['index']))
        sock=Socket();self.run_immediate(send_owner_payload(sock,self.data))
        self.assertEqual(sock.received,len(self.pages))

    def test_owner_wrong_ack_rejected(self):
        class Socket:
            async def send(inner,raw):pass
            async def recv(inner):return encode_wire(dict(schema_version=1,kind='map_page_ack',transfer_id='0'*64,index=0))
        with self.assertRaisesRegex(ValueError,'acknowledgement'):self.run_immediate(send_owner_payload(Socket(),self.data))


if __name__=='__main__':unittest.main()
