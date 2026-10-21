import copy
import struct
import tempfile
import unittest
from mavlink_identity import Heartbeats, crc
from health import HealthMonitor
from test_health import fleet


def heartbeat(sysid=1,compid=1,v2=False,signed=False,vehicle=2,autopilot=3,armed=False):
    payload=struct.pack('<IBBBBB',0,vehicle,autopilot,128 if armed else 0,4,3)
    header=bytes([0xfd,9,int(signed),0,1,sysid,compid,0,0,0]) if v2 else bytes([0xfe,9,1,sysid,compid,0])
    # Independent bitwise CRC reference rather than the observer's byte algorithm.
    value=0xffff
    for byte in header[1:]+payload+b'\x32':
        value ^= byte
        for _ in range(8):value=(value>>1)^ (0x8408 if value&1 else 0)
    return header+payload+struct.pack('<H',value)+(bytes(13) if signed else b'')


class IdentityTests(unittest.TestCase):
    def test_v1_v2_split_combined_signed_and_age(self):
        observer=Heartbeats();one=heartbeat();two=heartbeat(2,v2=True,signed=True,armed=True)
        observer.feed(b'noise'+one[:5],now=0);self.assertEqual(observer.snapshot(now=0)['aircraft'],[])
        observer.feed(one[5:]+two,now=1);rows=observer.snapshot(now=2)['aircraft']
        self.assertEqual([a['system_id'] for a in rows],[1,2]);self.assertTrue(rows[1]['armed']);self.assertTrue(rows[1]['signed']);self.assertFalse(rows[1]['signature_verified'])
        self.assertFalse(observer.snapshot(now=7)['aircraft'][0]['responding'])

    def test_bad_crc_gcs_auxiliary_and_zero_id_ignored(self):
        observer=Heartbeats();bad=bytearray(heartbeat());bad[-1]^=1
        observer.feed(bytes(bad)+heartbeat(255,vehicle=6)+heartbeat(compid=100)+heartbeat(autopilot=8)+heartbeat(0),now=0)
        self.assertEqual(observer.snapshot(now=0)['aircraft'],[])
        self.assertGreater(observer.invalid_heartbeats,0)
        observer.feed(heartbeat(3),now=1);self.assertEqual(observer.snapshot(now=1)['aircraft'][0]['system_id'],3)

    def test_noise_bounded_gap_resync_and_capacity(self):
        observer=Heartbeats();observer.feed(bytes(5000)+heartbeat()[:5],now=0)
        self.assertLessEqual(len(observer.buffer),279)
        observer.feed(heartbeat(2),now=10);self.assertEqual(observer.snapshot(now=10)['aircraft'][0]['system_id'],2)
        for n in range(1,40):observer.feed(heartbeat(n),now=11+n)
        self.assertLessEqual(len(observer.aircraft),16)
        observer.feed(b'x',now=200);self.assertEqual(observer.aircraft,{})

    def test_duplicate_change_and_stale_clear_with_persisted_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            health=HealthMonitor(folder);f=fleet();second=copy.deepcopy(f['devices'][0]);second['id']='two';f['devices'].append(second)
            observer=Heartbeats();observer.feed(heartbeat(1),now=0)
            r=f['routing']['routes'][0];r['mavlink']=observer.snapshot(now=1)
            r2=copy.deepcopy(r);r2['device_id']='two';f['routing']['routes'].append(r2)
            health.update(f,now=0)
            kinds=[a['kind'] for a in health.snapshot()['alerts']]
            self.assertEqual(kinds.count('duplicate_system_id'),2)
            self.assertEqual(HealthMonitor(folder).baselines,{'one':1,'two':1})
            r2['mavlink']=observer.snapshot(now=10);health.update(f,now=10)
            self.assertNotIn('duplicate_system_id',[a['kind'] for a in health.snapshot()['alerts']])
            changed=Heartbeats();changed.feed(heartbeat(2),now=10);r['mavlink']=changed.snapshot(now=10)
            health.update(f,now=11);self.assertIn('identity_changed',[a['kind'] for a in health.snapshot()['alerts']])
            changed.feed(heartbeat(3),now=11);r['mavlink']=changed.snapshot(now=11)
            health.update(f,now=12);self.assertIn('multiple_aircraft',[a['kind'] for a in health.snapshot()['alerts']])
