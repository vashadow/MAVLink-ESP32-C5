import http.client
import json
import unittest
from simulator import Simulation


class SimulatorTests(unittest.TestCase):
    def test_ten_drone_isolated_scenarios_and_read_only_dashboard(self):
        sim=Simulation(10,0)
        try:
            self.assertTrue(all(m.sock.getsockname()[0]=='127.0.0.1' and m.http.server_address[0]=='127.0.0.1' for m in sim.modules))
            self.assertEqual(sim.manager.router.endpoint[0],'127.0.0.1')
            for pair in sim.apps:
                self.assertTrue(all(s.getsockname()[0]=='127.0.0.1' for s in pair))
            c=http.client.HTTPConnection('127.0.0.1',sim.server.server_port)
            c.request('GET','/');r=c.getresponse();self.assertIn(b'SIMULATION ONLY',r.read())
            c.request('POST','/api/v1/inventory/apply',body=b'{}',headers={'Content-Type':'application/json'})
            r=c.getresponse();self.assertEqual(r.status,403);r.read();c.close()
            report=sim.checks();self.assertEqual(len(report['passed']),6);self.assertEqual(report['module_count'],10)
            folder=sim.folder
        finally:sim.close()
        self.assertFalse(folder.exists())
        self.assertTrue(all(not m.worker.is_alive() for m in sim.modules))

    def test_real_dashboard_port_and_invalid_counts_refused(self):
        with self.assertRaises(ValueError):Simulation(10,8090)
        for count in (0,2,101):
            with self.assertRaises(ValueError):Simulation(count,0)
