"""Fault injection for startup, persistent state and bounded HTTP handling."""
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from health import HealthMonitor
from fleet import Fleet
from inventory import InventoryManager
from server import make_server


class RobustnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / 'inventory.json'
        self.path.write_text(json.dumps({'devices': []}))
        self.manager = None

    def tearDown(self):
        if self.manager:
            self.manager.close()
        self.temp.cleanup()

    def test_late_startup_failure_stops_started_workers(self):
        workers = []
        original = InventoryManager._start_fleet
        def capture(*args):
            result = original(*args)
            workers.append(result)
            return result
        with patch.object(InventoryManager, '_start_fleet', side_effect=capture), patch('discovery.GatewayDiscovery', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                InventoryManager(self.path)
        self.assertTrue(workers[0][0].stop.is_set())
        self.assertFalse(workers[0][1].is_alive())
        self.manager = InventoryManager(self.path)

    def test_corrupt_pairing_identity_is_preserved_and_rejected(self):
        self.manager = InventoryManager(self.path)
        self.manager.close()
        for name in ('gateway-identity.json', 'gateway-pairings.json'):
            target = self.manager.private / name
            original = target.read_bytes() if target.exists() else None
            target.write_text('[]')
            with self.assertRaises(ValueError):
                InventoryManager(self.path)
            self.assertEqual(target.read_text(), '[]')
            if original is None:
                target.unlink()
            else:
                target.write_bytes(original)

    def test_invalid_health_rows_are_filtered(self):
        event = {'at':'2026-10-21T00:00:00+00:00', 'kind':'test', 'message':'saved', 'severity':'info', 'device_id':None}
        (self.root / 'health-events.json').write_text(json.dumps([None, [], {}, dict(event, severity='bad'), event]))
        health = HealthMonitor(self.root)
        self.assertEqual(health.events[0], event)
        self.assertEqual(health.events[1]['kind'], 'gateway_started')
        self.assertEqual(len(health.events), 2)

    def test_stopped_poll_queue_does_not_contact_more_modules(self):
        fleet = Fleet([])
        fleet.stop.set()
        with patch('fleet.http.client.HTTPConnection') as connection:
            fleet.poll({'id':'not-started'})
        connection.assert_not_called()

    def test_http_capacity_is_released_after_partial_request(self):
        self.manager = InventoryManager(self.path)
        server = make_server(self.manager, 0, management=self.manager)
        server.request_slots = threading.BoundedSemaphore(1)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        stalled = socket.create_connection(('127.0.0.1', server.server_port), timeout=2)
        try:
            stalled.sendall(b'GET /api/v1/session HTTP/1.0\r\n')
            deadline = time.monotonic() + 2
            while server.request_slots.acquire(blocking=False):
                server.request_slots.release()
                if time.monotonic() > deadline:
                    self.fail('Partial request was not accepted')
                time.sleep(.01)
            with socket.create_connection(('127.0.0.1', server.server_port), timeout=2) as excess:
                self.assertEqual(excess.recv(1), b'')
            stalled.sendall(f'Host: 127.0.0.1:{server.server_port}\r\n\r\n'.encode())
            self.assertIn(b'200 OK', stalled.recv(4096))
            stalled.close()
            deadline = time.monotonic() + 2
            while not server.request_slots.acquire(blocking=False):
                if time.monotonic() > deadline:
                    self.fail('Request slot was not released')
                time.sleep(.01)
            server.request_slots.release()
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            conn.request('GET', '/api/v1/session')
            response = conn.getresponse()
            token = json.loads(response.read())['token']
            conn.close()
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            conn.request('POST', '/api/v1/inventory', '[' * 1500 + '0' + ']' * 1500,
                         {'Content-Type':'application/json', 'X-Gateway-Token':token})
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
            conn.close()
        finally:
            stalled.close()
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
