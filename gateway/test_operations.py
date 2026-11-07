import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from inventory import InventoryManager, InventoryError, ConflictError
from server import make_server


class DeviceOperationsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        root=Path(self.temp.name)
        (root/'key').write_text('private-device-key')
        config=root/'inventory.json'
        config.write_text(json.dumps({'devices':[{'id':'one','host':'127.0.0.1','port':1,'key_file':'key'}]}))
        self.manager=InventoryManager(config)

    def tearDown(self):
        self.manager.close();self.temp.cleanup()

    def test_identify_targets_only_registered_device_with_private_key(self):
        with patch('inventory.http.client.HTTPConnection') as transport:
            transport.return_value.getresponse.return_value.status=200
            result=self.manager.identify('one')
            transport.assert_called_once_with('127.0.0.1',1,timeout=3)
            transport.return_value.request.assert_called_once_with('POST','/api/identify',body=b'',headers={'X-Bridge-Key':'private-device-key'})
            self.assertEqual(result,{'identified':True,'seconds':20,'id':'one'})
            self.assertNotIn('private-device-key',json.dumps(result))

    def test_unknown_busy_and_rejected_identify_do_not_report_success(self):
        with patch('inventory.http.client.HTTPConnection') as transport:
            with self.assertRaises(InventoryError):self.manager.identify('unknown')
            transport.assert_not_called()
            self.manager.updates.job={'id':'busy','active':True,'devices':[]}
            with self.assertRaises(ConflictError):self.manager.identify('one')
            transport.assert_not_called()
            self.manager.updates.job=None
            transport.return_value.getresponse.return_value.status=401
            with self.assertRaises(InventoryError):self.manager.identify('one')

    def test_identify_http_requires_local_session_and_is_disabled_in_simulation(self):
        for read_only in (False,True):
            server=make_server(self.manager,0,management=self.manager,read_only=read_only)
            worker=threading.Thread(target=server.serve_forever);worker.start()
            client=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            try:
                client.request('GET','/api/v1/session');response=client.getresponse();token=json.loads(response.read())['token']
                with patch.object(self.manager,'identify',return_value={'identified':True}) as identify:
                    for sent,expected in [('',403),(token,403 if read_only else 200)]:
                        client.request('POST','/api/v1/device/identify',body=b'{"id":"one"}',headers={'Content-Type':'application/json','X-Gateway-Token':sent})
                        response=client.getresponse();response.read();self.assertEqual(response.status,expected)
                    self.assertEqual(identify.call_count,0 if read_only else 1)
            finally:
                client.close();server.shutdown();server.server_close();worker.join()
