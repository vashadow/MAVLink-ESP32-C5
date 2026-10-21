import copy
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from inventory import InventoryManager, InventoryError, ConflictError
from server import make_server


def udp():
    s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.bind(('127.0.0.1',0));s.settimeout(1);return s


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.path=self.root/'local.inventory.json'
        (self.root/'original.key').write_text('original-password')
        self.original={'devices':[{'id':'one','name':'Original','host':'127.0.0.1','port':1,'key_file':'original.key'}]}
        self.path.write_text(json.dumps(self.original))
        self.manager=InventoryManager(self.path)

    def tearDown(self):
        self.manager.close();self.temp.cleanup()

    def body(self):
        view=self.manager.inventory()
        return {'revision':view['revision'],**copy.deepcopy(view['draft'])}

    def test_access_policy_persists_validates_and_logs_after_apply(self):
        module, app = self.enable_route()
        self.addCleanup(module.close)
        self.addCleanup(app.close)
        body=self.body();body['routing']['routes'][0]['clients'][0]['access']='monitor'
        view=self.manager.save(body)
        self.assertEqual(self.manager.router.snapshot()['routes'][0]['clients'][0]['access'],'control')
        self.manager.apply(view['revision'])
        self.assertEqual(self.manager.router.snapshot()['routes'][0]['clients'][0]['access'],'monitor')
        self.assertIn('app_access_changed',[e['kind'] for e in self.manager.health.snapshot()['events']])
        body=self.body();body['routing']['routes'][0]['clients'][0]['access']='invalid'
        with self.assertRaises(InventoryError):self.manager.save(body)

    def test_draft_apply_and_redaction(self):
        body=self.body();body['devices'][0].update(name='Renamed',password='replacement-password')
        view=self.manager.save(body)
        self.assertTrue(view['pending'])
        self.assertEqual(self.manager.snapshot()['devices'][0]['name'],'Original')
        self.assertEqual(json.loads(self.path.read_text()),self.original)
        self.assertNotIn('replacement-password',json.dumps(view))
        self.assertNotIn('original.key',json.dumps(view))
        self.assertNotIn('replacement-password',self.manager.draft_path.read_text())
        self.assertEqual((self.root/'original.key').read_text(),'original-password')
        self.manager.apply(view['revision'])
        self.assertEqual(self.manager.snapshot()['devices'][0]['name'],'Renamed')
        self.assertEqual(self.manager.fleet.devices[0]['_key'],'replacement-password')
        self.assertFalse(self.manager.inventory()['pending'])

    def test_browser_cannot_choose_server_key_file(self):
        body=self.body();body['devices'][0]['key_file']='../../untrusted-file'
        self.manager.save(body)
        saved=json.loads(self.manager.draft_path.read_text())
        self.assertEqual(saved['devices'][0]['key_file'],'original.key')
        self.assertNotIn('key_file',json.dumps(self.manager.inventory()))

    def test_discard_and_stale_revision(self):
        body=self.body();body['devices'][0]['name']='Draft'
        view=self.manager.save(body)
        with self.assertRaises(ConflictError): self.manager.save(body)
        with self.assertRaises(ConflictError): self.manager.apply(body['revision'])
        self.manager.discard(view['revision'])
        self.assertFalse(self.manager.inventory()['pending'])
        self.assertEqual(self.manager.inventory()['draft']['devices'][0]['name'],'Original')

    def test_add_remove_all_and_blank_password_retention(self):
        body=self.body();body['devices'].append({'id':'two','name':'Second','host':'127.0.0.2','port':80,'password':'second-password'})
        self.manager.save(body)
        body=self.body();body['devices'][1]['name']='Second edited';self.manager.save(body)
        self.manager.apply(self.manager.inventory()['revision'])
        self.assertEqual(self.manager.fleet.devices[1]['_key'],'second-password')
        body=self.body();body['devices']=[];body['routing']=None
        self.manager.save(body);self.manager.apply(self.manager.inventory()['revision'])
        self.assertEqual(self.manager.snapshot()['devices'],[])

    def test_duplicate_and_missing_password_rejected_without_changing_draft(self):
        for change in ('duplicate','password'):
            body=self.body()
            item=copy.deepcopy(body['devices'][0])
            if change=='password': item['id']='new-id'
            body['devices'].append(item)
            with self.assertRaises(InventoryError):self.manager.save(body)
            self.assertFalse(self.manager.inventory()['pending'])

    def enable_route(self):
        module,app,free=udp(),udp(),udp();listen=free.getsockname()[1];free.close()
        free=udp();reply=free.getsockname()[1];free.close()
        body=self.body();body['routing']={'bind':'127.0.0.1','port':listen,'routes':[
            {'device_id':'one','module_port':module.getsockname()[1],'clients':[
                {'id':'app','host':'127.0.0.1','port':app.getsockname()[1],'reply_port':reply}]}]}
        self.manager.save(body);self.manager.apply(self.manager.inventory()['revision'])
        return module,app

    def test_name_apply_keeps_live_route_and_conflict_keeps_old_route(self):
        module,app=self.enable_route()
        try:
            router=self.manager.router
            body=self.body();body['devices'][0]['name']='Name only'
            self.manager.save(body);self.manager.apply(self.manager.inventory()['revision'])
            self.assertIs(self.manager.router,router)
            module.sendto(b'unchanged bytes',router.endpoint)
            self.assertEqual(app.recvfrom(2048)[0],b'unchanged bytes')
            occupied=udp()
            try:
                body=self.body();body['routing']['routes'][0]['clients'][0]['reply_port']=occupied.getsockname()[1]
                self.manager.save(body)
                with self.assertRaises(InventoryError):self.manager.apply(self.manager.inventory()['revision'])
                self.assertIs(self.manager.router,router)
                self.assertTrue(router.snapshot()['running'])
            finally:occupied.close()
        finally:module.close();app.close()

    def test_persistence_failure_restores_previous_route(self):
        module,app=self.enable_route()
        try:
            old_endpoint=self.manager.router.endpoint
            free=udp();new_port=free.getsockname()[1];free.close()
            body=self.body();body['routing']['port']=new_port
            self.manager.save(body)
            from inventory import atomic_json
            def fail_active(path,value):
                if path==self.manager.path:raise OSError('simulated disk error')
                return atomic_json(path,value)
            with patch('inventory.atomic_json',side_effect=fail_active):
                with self.assertRaises(InventoryError):self.manager.apply(self.manager.inventory()['revision'])
            self.assertEqual(self.manager.router.endpoint,old_endpoint)
            module.sendto(b'rollback works',old_endpoint)
            self.assertEqual(app.recvfrom(2048)[0],b'rollback works')
        finally:module.close();app.close()

    def test_backup_failure_does_not_stop_old_route(self):
        module,app=self.enable_route()
        try:
            old=self.manager.router
            free=udp();candidate=free.getsockname()[1];free.close()
            body=self.body();body['routing']['port']=candidate;self.manager.save(body)
            with patch('inventory.atomic_json',side_effect=OSError('backup error')):
                with self.assertRaises(InventoryError):self.manager.apply(self.manager.inventory()['revision'])
            self.assertIs(self.manager.router,old)
            self.assertTrue(old.snapshot()['running'])
        finally:module.close();app.close()

    def test_http_mutations_require_local_session_and_same_origin(self):
        server=make_server(self.manager,0,management=self.manager)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def req(path,body=None,token=None,origin=None):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            headers={'Content-Type':'application/json'}
            if token:headers['X-Gateway-Token']=token
            if origin:headers['Origin']=origin
            conn.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),headers)
            response=conn.getresponse();value=json.loads(response.read());code=response.status;conn.close();return code,value
        try:
            self.assertEqual(req('/api/v1/inventory/draft',self.body())[0],403)
            token=req('/api/v1/session')[1]['token']
            self.assertEqual(req('/api/v1/inventory/draft',self.body(),token,'http://foreign.example')[0],403)
            body=self.body();body['devices'][0]['name']='Via API'
            code,result=req('/api/v1/inventory/draft',body,token)
            self.assertEqual(code,200);self.assertTrue(result['pending'])
            self.assertEqual(req('/api/v1/inventory/test',{'id':'one'},token)[1]['error'],'Device unreachable')
            self.assertNotIn('original-password',json.dumps(result))
            self.assertEqual(req('/api/v1/inventory/apply',{'revision':result['revision']},token)[0],200)
        finally:server.shutdown();server.server_close();thread.join()


if __name__=='__main__': unittest.main()
