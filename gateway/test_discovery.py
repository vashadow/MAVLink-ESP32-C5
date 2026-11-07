import copy
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from discovery import request_fields,proof
from inventory import InventoryManager


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.path=self.root/'inventory.json'
        (self.root/'key').write_text('test-device-password')
        self.path.write_text(json.dumps({'devices':[{'id':'one','host':'127.0.0.1','port':1,'key_file':'key'}]}))
        self.manager=InventoryManager(self.path);self.discovery=self.manager.discovery
        self.discovery.pairs={'one':'001122334455'}
        self.manager.routing_config={'bind':'127.0.0.1','port':14600,'routes':[{'device_id':'one','peer':('127.0.0.1',14610),'clients':[]}]}
        self.request={'magic':'MAVGW1','nonce':'a'*32,'mac':'001122334455','gateway':self.discovery.gateway_id,'local_port':14610}
    def tearDown(self):self.manager.close();self.temp.cleanup()

    def test_unpaired_announces_but_cannot_get_routing(self):
        j=dict(self.request,gateway='')
        self.assertIsNone(self.discovery.response(json.dumps(j).encode(),('127.0.0.1',12345)))
        snapshot=self.discovery.snapshot();self.assertEqual(snapshot['candidates'][0]['mac'],j['mac'])
        self.assertNotIn('_time',snapshot['candidates'][0]);self.assertNotIn('test-device-password',json.dumps(snapshot))

    def test_signed_response_bound_to_nonce_mac_gateway_ip_and_ports(self):
        result=json.loads(self.discovery.response(json.dumps(self.request).encode(),('127.0.0.1',12345)))
        text=f"MAVGW1|{'a'*32}|001122334455|{self.discovery.gateway_id}|127.0.0.1|14600|14610"
        expected=hmac.new(b'test-device-password',text.encode(),hashlib.sha256).hexdigest()
        self.assertEqual(result['hmac'],expected)
        for field,value in [('gateway','b'*32),('mac','112233445566'),('local_port',14555)]:
            j=dict(self.request);j[field]=value
            self.assertIsNone(self.discovery.response(json.dumps(j).encode(),('127.0.0.1',12345)))
        self.assertIsNone(self.discovery.response(json.dumps(self.request).encode(),('127.0.0.2',12345)))
        self.assertNotEqual(expected,proof('wrong-key','a'*32,'001122334455',self.discovery.gateway_id,'127.0.0.1',14600,14610))
        self.assertNotEqual(expected,proof('test-device-password','b'*32,'001122334455',self.discovery.gateway_id,'127.0.0.1',14600,14610))

    def test_named_announcements_are_bounded_and_remain_unverified(self):
        named=dict(self.request,gateway='',device_name='ShowDrone2',hostname='showdrone2')
        self.assertIsNone(self.discovery.response(json.dumps(named).encode(),('127.0.0.1',12345)))
        candidate=self.discovery.snapshot()['candidates'][0]
        self.assertEqual(candidate['device_name'],'ShowDrone2')
        self.assertEqual(candidate['hostname'],'showdrone2')
        self.assertEqual(self.discovery.pairs,{'one':'001122334455'})
        for field,value in [('device_name','<script>'),('device_name','a'*33),('hostname','wrong'),('device_name',True),('hostname',[])]:
            with self.assertRaises(ValueError):request_fields(json.dumps(dict(named,**{field:value})).encode())
        # Optional names never change the existing routing authentication proof.
        named['gateway']=self.discovery.gateway_id
        self.assertEqual(json.loads(self.discovery.response(json.dumps(named).encode(),('127.0.0.1',12345)))['hmac'],json.loads(self.discovery.response(json.dumps(self.request).encode(),('127.0.0.1',12345)))['hmac'])

    def test_bad_requests_bounded(self):
        for data in (b'bad',b'x'*385,b'[]',json.dumps(dict(self.request,local_port=True)).encode(),json.dumps(dict(self.request,nonce='bad')).encode()):
            with self.assertRaises(ValueError):request_fields(data)
        for n in range(110):
            j=dict(self.request,mac=f'{n:012x}',gateway='')
            self.discovery.response(json.dumps(j).encode(),('127.0.0.1',12345))
        self.assertLessEqual(len(self.discovery.candidates),100)

    def test_identity_persistence_and_inventory_draft_preserves_listener(self):
        identity=self.discovery.gateway_id
        self.manager.active['discovery']={'enabled':False}
        view=self.manager.inventory();body=dict(view['draft'],revision=view['revision'])
        self.manager.save(body)
        self.assertEqual(json.loads(self.manager.draft_path.read_text())['discovery'],{'enabled':False})
        self.assertEqual(json.loads((self.manager.private/'gateway-identity.json').read_text())['id'],identity)

    def test_initial_pair_and_unpair_use_authenticated_module_api(self):
        owner=self;requests=[]
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.assertEqual(self.headers.get('X-Bridge-Key'),'test-device-password')
                data=json.dumps({'module_mac':'001122334455','local_port':14610}).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_POST(self):
                owner.assertEqual(self.path,'/api/gateway');owner.assertEqual(self.headers.get('X-Bridge-Key'),'test-device-password')
                requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200);self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'ok')
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            config=json.loads(self.path.read_text());config['devices'][0]['port']=server.server_port;self.path.write_text(json.dumps(config))
            self.manager.active['discovery']={'enabled':True}
            self.discovery.pairs={}
            result=self.discovery.pair('one');self.assertTrue(result['reboot_requested'])
            self.assertEqual(requests[-1],{'enabled':True,'gateway':self.discovery.gateway_id})
            self.assertEqual(json.loads(self.discovery.pair_path.read_text()),{'one':'001122334455'})
            self.discovery.pair('one',unpair=True)
            self.assertEqual(requests[-1],{'enabled':False,'gateway':''});self.assertEqual(self.discovery.pairs,{})
        finally:server.shutdown();server.server_close();thread.join()

    def test_listener_toggle_preserves_pending_draft(self):
        view=self.manager.inventory();body=dict(view['draft'],revision=view['revision'])
        body['devices'][0]['name']='Pending name'
        self.manager.save(body)
        self.discovery.enable(False)
        view=self.manager.inventory()
        self.assertEqual(view['draft']['devices'][0]['name'],'Pending name')
        self.assertNotEqual(view['active']['devices'][0]['name'],'Pending name')
        self.assertTrue(view['pending'])
        self.assertEqual(json.loads(self.path.read_text())['discovery'],{'enabled':False})
