import copy
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from firmware import inspect_image, FirmwareUpdates, firmware_confirmed
from inventory import InventoryManager, ConflictError
from server import make_server


def image():
    data=bytearray(512);data[0]=0xe9
    struct.pack_into('<H',data,12,0x17);struct.pack_into('<I',data,32,0xabcd5432)
    data[48:53]=b'9.9.9';data[80:97]=b'mavlink_esp32_c5\0\0'
    return bytes(data)


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
        (root/'key').write_text('private-password')
        self.path=root/'inventory.json'
        self.path.write_text(json.dumps({'devices':[{'id':x,'host':'127.0.0.1','port':1,'key_file':'key'} for x in ('one','two')]}))
        self.manager=InventoryManager(self.path);self.up=self.manager.updates
        self.up.interval=.001;self.up.timeout=.03
        self.up.stage(image())

    def tearDown(self):
        self.manager.close();self.temp.cleanup()

    def start(self):
        self.up.start({'image_id':self.up.image['id'],'devices':['one','two']})
        self.up.thread.join(2);self.assertFalse(self.up.busy)
        return self.up.snapshot()['job']

    def test_explicit_ota_state_cannot_be_mistaken_for_confirmation(self):
        legacy = {'firmware_pending_verify': False}
        self.assertTrue(firmware_confirmed(legacy))
        for state in ('factory', 'unavailable', 'undefined', 'new', 'pending_verify', 'invalid', 'aborted'):
            self.assertFalse(firmware_confirmed(dict(legacy, firmware_state=state, firmware_confirmed=True)))
        self.assertFalse(firmware_confirmed(dict(legacy, firmware_state='valid', firmware_confirmed=False)))
        self.assertFalse(firmware_confirmed(dict(legacy, firmware_state='valid')))
        self.assertTrue(firmware_confirmed(dict(legacy, firmware_state='valid', firmware_confirmed=True)))

    def test_image_rejection(self):
        self.assertEqual(inspect_image(image())['version'],'9.9.9')
        for data in (b'bad',image()[:100],bytes(512)):
            with self.assertRaises(ValueError):inspect_image(data)
        bad=bytearray(image());bad[12]=9
        with self.assertRaises(ValueError):inspect_image(bad)

    def test_sequential_transport_and_confirmation(self):
        events=[];state={'one':0,'two':0}
        class Connection:
            def __init__(self,*args,**kwargs):pass
            def request(self,method,path,body,headers):
                self_device='one' if state['one']==0 else 'two'
                if self_device=='two':self_test.assertEqual(state['one'],2)
                events.append(self_device);state[self_device]=1
                self_test.assertEqual(headers['X-Bridge-Key'],'private-password')
                self_test.assertEqual(body,image())
            def getresponse(self):return self
            status=200
            def read(self,*args):return b'installed'
            def close(self):pass
        self_test=self
        def status(device):
            n=state[device['id']]
            if n==1:state[device['id']]=2
            return {'connected':True,'firmware_slot':'ota_1' if n else 'ota_0','firmware_version':'9.9.9','firmware_pending_verify':n==1,'reboot_pending':False}
        with patch.object(self.up,'_status',side_effect=status),patch('firmware.http.client.HTTPConnection',Connection):
            job=self.start()
        self.assertEqual(events,['one','two']);self.assertEqual(job['state'],'completed')
        self.assertTrue(all(d['state']=='confirmed' for d in job['devices']))
        self.assertNotIn('private-password',self.up.history.read_text())

    def test_two_http_modules_return_before_next_upload(self):
        events=[];servers=[];threads=[]
        def handler(identity):
            state={'uploaded':False,'polls':0}
            class Module(BaseHTTPRequestHandler):
                def do_GET(self):
                    if state['uploaded']:state['polls']+=1
                    confirmed=state['uploaded'] and state['polls']>=3
                    if confirmed and identity+' confirmed' not in events:events.append(identity+' confirmed')
                    value={'connected':True,'firmware_slot':'ota_1' if state['uploaded'] else 'ota_0','firmware_version':'9.9.9','firmware_pending_verify':state['uploaded'] and not confirmed,'reboot_pending':False}
                    body=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                def do_POST(self):
                    self_test.assertEqual(self.headers['X-Bridge-Key'],'private-password')
                    self_test.assertEqual(self.rfile.read(int(self.headers['Content-Length'])),image())
                    events.append(identity+' upload');state['uploaded']=True
                    self.send_response(200);self.send_header('Content-Length','2');self.end_headers();self.wfile.write(b'ok')
                def log_message(self,*args):pass
            return Module
        self_test=self
        try:
            config=json.loads(self.path.read_text())
            for device in config['devices']:
                server=ThreadingHTTPServer(('127.0.0.1',0),handler(device['id']));servers.append(server)
                thread=threading.Thread(target=server.serve_forever);thread.start();threads.append(thread)
                device['port']=server.server_port
            self.path.write_text(json.dumps(config));self.up.timeout=2
            job=self.start()
            self.assertEqual(job['state'],'completed')
            self.assertLess(events.index('one confirmed'),events.index('two upload'))
        finally:
            for server in servers:server.shutdown();server.server_close()
            for thread in threads:thread.join()

    def test_offline_stops_queue(self):
        with patch.object(self.up,'_status',return_value=None):job=self.start()
        self.assertEqual([d['state'] for d in job['devices']],['failed','skipped'])

    def test_rollback_never_advances_and_busy_blocks_apply(self):
        entered=threading.Event();release=threading.Event()
        def update(index,*args):
            entered.set();release.wait(2);raise ValueError('Rollback detected')
        with patch.object(self.up,'_update',side_effect=update):
            self.up.start({'image_id':self.up.image['id'],'devices':['one','two']});self.assertTrue(entered.wait(1))
            try:
                with self.assertRaises(ConflictError):self.manager.apply(self.manager.inventory()['revision'])
                with self.assertRaises(ConflictError):self.up.stage(image())
                with self.assertRaises(ConflictError):self.up.start({})
            finally:release.set();self.up.thread.join(2)
        job=self.up.snapshot()['job'];self.assertEqual(job['state'],'stopped');self.assertEqual(job['devices'][1]['state'],'skipped')

    def test_unconfirmed_slot_and_wrong_version_stop_queue(self):
        baseline={'connected':True,'firmware_slot':'ota_0','firmware_version':'old','firmware_pending_verify':False,'reboot_pending':False}
        class Connection:
            status=200
            def __init__(self,*args,**kwargs):pass
            def request(self,*args,**kwargs):pass
            def getresponse(self):return self
            def read(self,*args):return b'ok'
            def close(self):pass
        for after in (baseline,dict(baseline,firmware_slot='ota_1',firmware_version='wrong'),dict(baseline,firmware_slot='ota_1',firmware_version='9.9.9',firmware_pending_verify=True),dict(baseline,firmware_slot='ota_1',firmware_version='9.9.9',firmware_state='unavailable',firmware_confirmed=False)):
            calls=[0]
            def status(device):
                calls[0]+=1
                return baseline if calls[0]==1 else after
            with patch.object(self.up,'_status',side_effect=status),patch('firmware.http.client.HTTPConnection',Connection):job=self.start()
            self.assertEqual(job['state'],'stopped')
            self.assertEqual(job['devices'][1]['state'],'skipped')

    def test_restart_does_not_resume(self):
        self.up.history.write_text(json.dumps({'id':'interrupted-job','active':True,'devices':[{'id':'one','state':'verifying'}]}))
        restored=FirmwareUpdates(self.manager)
        self.assertFalse(restored.busy);self.assertEqual(restored.job['state'],'interrupted');self.assertIsNone(restored.thread)

    def test_shutdown_during_preflight_never_uploads(self):
        def status(device):
            self.up.stop.set()
            return {'connected':True,'firmware_slot':'ota_0','firmware_pending_verify':False,'reboot_pending':False}
        with patch.object(self.up,'_status',side_effect=status), patch('firmware.http.client.HTTPConnection') as transport:
            job=self.start()
        transport.assert_not_called()
        self.assertEqual(job['state'],'stopped')
        self.assertEqual(job['devices'][1]['state'],'skipped')

    def test_malformed_saved_jobs_do_not_break_startup(self):
        for value in (None, [], {'active':True}, {'id':'bad','active':True,'devices':[None]}):
            self.up.history.write_text(json.dumps(value))
            self.assertIsNone(FirmwareUpdates(self.manager).job)

    def test_worker_start_failure_is_not_an_active_job(self):
        with patch('firmware.threading.Thread.start',side_effect=RuntimeError('unavailable')):
            with self.assertRaises(ValueError):
                self.up.start({'image_id':self.up.image['id'],'devices':['one']})
        self.assertFalse(self.up.busy)
        self.manager.close()

    def test_closed_manager_rejects_new_updates(self):
        self.manager.close()
        with self.assertRaises(ConflictError):self.up.stage(image())
        with self.assertRaises(ConflictError):self.up.start({})

    def test_http_binary_auth_and_metadata(self):
        server=make_server(self.manager,0,management=self.manager)
        thread=threading.Thread(target=server.serve_forever);thread.start()
        def request(method,path,body=None,headers=None):
            c=http.client.HTTPConnection('127.0.0.1',server.server_port)
            c.request(method,path,body=body,headers=headers or {});r=c.getresponse();result=(r.status,json.loads(r.read()));c.close();return result
        try:
            code,_=request('POST','/api/v1/firmware/image',image(),{'Content-Type':'application/octet-stream'})
            self.assertEqual(code,403)
            _,session=request('GET','/api/v1/session')
            headers={'Content-Type':'application/octet-stream','X-Gateway-Token':session['token']}
            code,body=request('POST','/api/v1/firmware/image',image(),headers)
            self.assertEqual(code,200);self.assertEqual(body['image']['version'],'9.9.9')
            self.assertNotIn('private-password',json.dumps(body))
            headers['Origin']='https://evil.example'
            self.assertEqual(request('POST','/api/v1/firmware/image',image(),headers)[0],403)
        finally:server.shutdown();server.server_close();thread.join()


if __name__=='__main__':unittest.main()
