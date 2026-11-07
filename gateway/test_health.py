import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fleet import utc_now
from health import HealthMonitor


def fleet():
    return {'devices':[{'id':'one','name':'Drone one','online':True,'last_attempt':utc_now(),'last_seen':utc_now(),
                        'status':{'connected':True,'rssi':-40,'uart_rx_bytes':100,'firmware_version':'0.3.4','firmware_pending_verify':False}}],
            'routing':{'enabled':True,'running':True,'routes':[{'device_id':'one','last_downlink':utc_now(),
                        'clients':[{'id':'mp','last_downlink':utc_now(),'last_uplink':None}]}]}}


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.health=HealthMonitor(self.root)
    def tearDown(self):self.temp.cleanup()
    def kinds(self):return {a['kind'] for a in self.health.snapshot()['alerts']}

    def test_initial_offline_recovery_and_no_duplicate_events(self):
        f=fleet();self.health.update(f,now=0);self.assertEqual(self.kinds(),set())
        f['devices'][0]['online']=False
        self.health.update(f,now=3);count=len(self.health.events)
        self.health.update(f,now=6);self.assertEqual(len(self.health.events),count);self.assertIn('offline',self.kinds())
        f['devices'][0]['online']=True;self.health.update(f,now=9)
        self.assertNotIn('offline',self.kinds());self.assertIn('recovered',{e['kind'] for e in self.health.events})

    def test_weak_signal_hysteresis_and_stale_values(self):
        f=fleet();s=f['devices'][0]['status'];s['rssi']=-76
        self.health.update(f,now=0);self.assertIn('weak_wifi',self.kinds())
        s['rssi']=-72;self.health.update(f,now=3);self.assertIn('weak_wifi',self.kinds())
        s['rssi']=-70;self.health.update(f,now=6);self.assertNotIn('weak_wifi',self.kinds())
        f['devices'][0]['online']=False;s['rssi']=-90;self.health.update(f,now=9)
        self.assertNotIn('weak_wifi',self.kinds())

    def test_uart_idle_and_reboot_counter_reset(self):
        f=fleet();self.health.update(f,now=0);self.health.update(f,now=16)
        self.assertIn('telemetry_stale',self.kinds())
        f['devices'][0]['status']['uart_rx_bytes']=1;self.health.update(f,now=17)
        self.assertNotIn('telemetry_stale',self.kinds())
        f['devices'][0]['status'].pop('uart_rx_bytes');self.health.update(f,now=33)
        self.assertEqual(self.health.snapshot()['devices'][0]['telemetry'],'unknown')

    def test_stale_status_waiting_and_route_traffic(self):
        f=fleet();f['devices'][0].update(online=False,last_attempt=None,last_seen=None)
        self.health.update(f,now=0);self.assertNotIn('offline',self.kinds())
        f['routing']['routes'][0]['last_downlink']=None
        self.health.update(f,now=16);self.assertIn('status_stale',self.kinds());self.assertIn('route_stale',self.kinds())
        f=fleet();f['devices'][0]['last_seen']=(datetime.now(timezone.utc)-timedelta(seconds=20)).isoformat()
        self.health.update(f,now=17);self.assertIn('status_stale',self.kinds());self.assertEqual(self.health.snapshot()['devices'][0]['telemetry'],'unknown')
        self.assertEqual(self.health.snapshot()['devices'][0]['clients'][0]['uplink'],'idle')

    def test_disconnect_window_and_routing_stop(self):
        f=fleet();self.health.update(f,now=0)
        for n in range(3):
            f['devices'][0]['online']=False;self.health.update(f,now=n*6+1)
            f['devices'][0]['online']=True;self.health.update(f,now=n*6+2)
        self.assertIn('repeated_disconnects',self.kinds())
        self.health.update(f,now=140);self.assertNotIn('repeated_disconnects',self.kinds())
        f['routing']['running']=False;self.health.update(f,now=141);self.assertIn('routing_stopped',self.kinds())

    def test_boot_diagnostics_alerts_only_use_fresh_samples(self):
        f=fleet();s=f['devices'][0]['status']
        s.update(boot_unexpected_image=True, diagnostics_saved=False, firmware_state='unavailable')
        self.health.update(f,now=0)
        expected={'boot_unexpected_image','diagnostics_unsaved','firmware_state_unknown'}
        self.assertTrue(expected <= self.kinds())
        f['devices'][0]['online']=False;self.health.update(f,now=1)
        self.assertFalse(expected & self.kinds())

    def test_firmware_comparison_ignores_offline(self):
        f=fleet();two=copy.deepcopy(f['devices'][0]);two['id']='two';two['status']['firmware_version']='0.3.3';f['devices'].append(two)
        self.health.update(f,now=0);self.assertIn('firmware_mixed',self.kinds())
        two['online']=False;self.health.update(f,now=1);self.assertNotIn('firmware_mixed',self.kinds())
        f['devices'][0]['status']['firmware_version']='0.3.5';self.health.update(f,now=2)
        self.assertIn('firmware_changed',{e['kind'] for e in self.health.events})

    def test_history_bounded_persisted_and_no_replayed_old_job(self):
        job={'id':'old','active':False,'devices':[{'id':'one','state':'confirmed'}]}
        self.health.seed_job(job);self.health.update(fleet(),job,now=0)
        self.assertNotIn('update_confirmed',{e['kind'] for e in self.health.events})
        job['id']='new';self.health.update(fleet(),job,now=1)
        self.assertIn('update_confirmed',{e['kind'] for e in self.health.events})
        for n in range(510):self.health._event(None,'test','info',str(n))
        self.health.update(fleet(),job,now=2)
        self.assertEqual(len(json.loads(self.health.path.read_text())),500)
        restored=HealthMonitor(self.root);self.assertEqual(len(restored.events),500)
        self.assertEqual(restored.events[-2]['message'],'509')

    def test_persistence_failure_keeps_monitoring_and_retries(self):
        with patch('inventory.atomic_json',side_effect=OSError('private path')):
            self.health.update(fleet(),now=0)
        self.assertIsNotNone(self.health.snapshot()['persistence_error'])
        self.assertNotIn('private path',json.dumps(self.health.snapshot()))
        self.health.update(fleet(),now=1);self.assertIsNone(self.health.snapshot()['persistence_error'])

    def test_inventory_removal_retires_conditions_without_recovery(self):
        f=fleet();f['devices'][0]['online']=False;self.health.update(f,now=0)
        f['devices']=[];self.health.update(f,now=1)
        self.assertEqual(self.kinds(),set());self.assertEqual(self.health.snapshot()['summary']['registered'],0)
        self.assertNotIn('offline_cleared',{e['kind'] for e in self.health.events})
