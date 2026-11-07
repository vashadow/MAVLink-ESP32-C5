import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from server import Fleet, load_devices, make_server


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.mode = 'ok'
        self.counter, self.uptime = 100, 50
        owner = self
        class Fake(BaseHTTPRequestHandler):
            def do_GET(self):
                assert self.path == '/api/status'
                assert self.headers['X-Bridge-Key'] == 'test-password'
                self.send_response(401 if owner.mode == 'auth' else 200)
                self.end_headers()
                body = b'not-json' if owner.mode == 'invalid' else json.dumps({
                    'connected': True, 'uart_rx_bytes': owner.counter, 'uptime_seconds': owner.uptime,
                    'firmware_state':'valid', 'firmware_confirmed':True, 'boot_count':3, 'reset_reason':'software restart', 'uart_frame_errors':2, 'udp_oversized_drops':1, 'uart_rx_age_ms':17,
                    'firmware_version': 'test', 'bssid': '02:00:00:00:00:01',
                    'device_name':'ShowDrone2', 'hostname':'showdrone2', 'mdns_hostname':'showdrone2.local', 'password': 'must-not-leak',
                    'access_key': 'test-password'}).encode()
                self.wfile.write(body)
            def log_message(self, *_args): pass
        self.fake = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        self.worker = threading.Thread(target=self.fake.serve_forever, daemon=True)
        self.worker.start()
        self.device = {'id':'test-01','name':'Test module','host':'127.0.0.1',
                       'port':self.fake.server_port,'_key':'test-password'}
        self.fleet = Fleet([self.device], timeout=2)

    def tearDown(self):
        self.fake.shutdown()
        self.fake.server_close()
        self.worker.join()

    def test_poll_redaction_and_stale(self):
        self.fleet.poll(self.device)
        snapshot = self.fleet.snapshot()
        self.assertTrue(snapshot['devices'][0]['online'])
        self.assertEqual(snapshot['devices'][0]['status']['bssid'], '02:00:00:00:00:01')
        self.assertEqual(snapshot['devices'][0]['status']['device_name'], 'ShowDrone2')
        self.assertEqual(snapshot['devices'][0]['status']['mdns_hostname'], 'showdrone2.local')
        for key, expected in {'firmware_state':'valid','firmware_confirmed':True,'boot_count':3,'reset_reason':'software restart','uart_frame_errors':2,'udp_oversized_drops':1,'uart_rx_age_ms':17}.items():
            self.assertEqual(snapshot['devices'][0]['status'][key], expected)
        self.assertNotIn('test-password', json.dumps(snapshot))
        self.assertNotIn('must-not-leak', json.dumps(snapshot))
        self.mode = 'auth'
        self.fleet.poll(self.device)
        row = self.fleet.snapshot()['devices'][0]
        self.assertFalse(row['online'])
        self.assertEqual(row['error'], 'Authentication failed')
        self.assertEqual(row['status']['firmware_version'], 'test')
        self.assertIsNone(row['rates'])
        self.mode = 'invalid'
        self.fleet.poll(self.device)
        self.assertEqual(self.fleet.snapshot()['devices'][0]['error'], 'Invalid device response')
        unreachable = dict(self.device, port=0)
        self.fleet.poll(unreachable)
        self.assertEqual(self.fleet.snapshot()['devices'][0]['error'], 'Device unreachable')

    def test_rates_reset_on_reboot(self):
        # Windows can return identical monotonic timestamps for adjacent fast polls.
        with patch('fleet.time.monotonic', return_value=10):
            self.fleet.poll(self.device)
        self.counter = 200
        with patch('fleet.time.monotonic', return_value=20):
            self.fleet.poll(self.device)
        self.assertEqual(self.fleet.snapshot()['devices'][0]['rates']['uart_rx_bytes_per_second'], 10)
        self.counter, self.uptime = 10, 1
        with patch('fleet.time.monotonic', return_value=30):
            self.fleet.poll(self.device)
        self.assertIsNone(self.fleet.snapshot()['devices'][0]['rates'])

    def test_local_api_read_only(self):
        self.fleet.poll(self.device)
        server = make_server(self.fleet, 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with urlopen(base+'/api/v1/devices') as response:
                self.assertEqual(json.load(response)['api_version'], 1)
            with self.assertRaises(HTTPError) as caught:
                urlopen(Request(base+'/api/v1/devices', data=b'{}'))
            self.assertEqual(caught.exception.code, 501)
            with self.assertRaises(HTTPError) as caught:
                urlopen(Request(base+'/', headers={'Host':'foreign.example'}))
            self.assertEqual(caught.exception.code, 403)
        finally:
            server.shutdown(); server.server_close(); worker.join()

    def test_inventory_keys_and_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'key').write_text('test-password')
            config = root/'inventory.json'
            item = {'id':'one','host':'127.0.0.1','key_file':'key'}
            config.write_text(json.dumps({'devices':[item]}))
            self.assertEqual(load_devices(config)[0]['_key'], 'test-password')
            config.write_text(json.dumps({'devices':[item,item]}))
            with self.assertRaises(ValueError): load_devices(config)


if __name__ == '__main__': unittest.main()
