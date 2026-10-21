"""Isolated loopback-only fleet lab. No real inventory, firmware or LAN destinations."""
import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import struct
import tempfile
import threading
import time
from firmware import inspect_image
from inventory import InventoryManager
from mavlink_identity import crc
from server import make_server

LOOPBACK = '127.0.0.1'


def packet(message, payload, extra, system=255, component=190):
    head=bytes([0xfd,len(payload),0,0,0,system,component,message,0,0])
    return head+payload+struct.pack('<H',crc(head[1:]+payload+bytes([extra])))


def heartbeat(system):
    return packet(0,struct.pack('<IBBBBB',0,2,3,0,4,3),50,system,1)


def firmware_fixture():
    """Descriptor fixture only: intentionally not a flashable firmware image."""
    data=bytearray(512);data[0]=0xe9
    struct.pack_into('<H',data,12,0x17);struct.pack_into('<I',data,32,0xabcd5432)
    data[48:55]=b'sim-new';data[80:96]=b'mavlink_esp32_c5\0'
    return bytes(data)


def udp():
    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    if hasattr(socket,'SIO_UDP_CONNRESET'):sock.ioctl(socket.SIO_UDP_CONNRESET,False)
    sock.bind((LOOPBACK,0));sock.setblocking(False)
    return sock


def wait_for(condition, timeout=8):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        result=condition()
        if result:return result
        time.sleep(.03)
    raise AssertionError('Simulator condition timed out')


class Module:
    def __init__(self, index, key, events):
        self.system=index;self.key=key;self.events=events;self.online=True;self.reject_update=False
        self.slot='ota_0';self.version='sim-old';self.pending=False;self.ready=0
        self.received=[];self.rx=0;self.destination=None;self.stop=threading.Event();self.lock=threading.Lock()
        self.sock=udp();owner=self
        class Handler(BaseHTTPRequestHandler):
            def reply(self,code,value):
                data=json.dumps(value).encode();self.send_response(code);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.headers.get('X-Bridge-Key')!=owner.key:return self.reply(401,{})
                with owner.lock:
                    if not owner.online:return self.reply(503,{})
                    if owner.pending and time.monotonic()>=owner.ready:
                        owner.pending=False;owner.events.append((owner.system,'confirmed'))
                    self.reply(200,{'connected':True,'recovery':False,'rssi':-40,'uart_rx_bytes':owner.rx,
                                   'firmware_version':owner.version,'firmware_slot':owner.slot,
                                   'firmware_pending_verify':owner.pending,'reboot_pending':False,'uptime_seconds':100})
            def do_POST(self):
                if self.headers.get('X-Bridge-Key')!=owner.key:return self.reply(401,{})
                if self.path!='/api/firmware':return self.reply(404,{})
                data=self.rfile.read(int(self.headers.get('Content-Length','0')))
                with owner.lock:
                    owner.events.append((owner.system,'upload'))
                    if owner.reject_update:return self.reply(400,{})
                    metadata=inspect_image(data);owner.version=metadata['version']
                    owner.slot='ota_1' if owner.slot=='ota_0' else 'ota_0';owner.pending=True;owner.ready=time.monotonic()+.15
                    self.reply(200,{'installed':True})
            def log_message(self,*args):pass
        self.http=ThreadingHTTPServer((LOOPBACK,0),Handler);self.http.daemon_threads=True
        self.http_thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.http_thread.start()
        self.worker=threading.Thread(target=self.run,daemon=True);self.worker.start()

    def run(self):
        while not self.stop.wait(.2):
            with self.lock:
                if self.online and self.destination:
                    data=heartbeat(self.system);self.sock.sendto(data,self.destination);self.rx+=len(data)
                while True:
                    try:data,source=self.sock.recvfrom(4096)
                    except BlockingIOError:break
                    self.received.append(data)

    def close(self):
        self.stop.set();self.worker.join();self.http.shutdown();self.http.server_close();self.http_thread.join();self.sock.close()


class Simulation:
    def __init__(self,count=10,dashboard_port=0):
        if not 3<=count<=100:raise ValueError('Use 3-100 simulated modules')
        if dashboard_port==8090:raise ValueError('Port 8090 is reserved for the real gateway')
        self.resources=contextlib.ExitStack();self.modules=[];self.apps=[];self.events=[];self.manager=None;self.server=None
        try:
            self.folder=Path(self.resources.enter_context(tempfile.TemporaryDirectory(prefix='mavlink-sim-')))
            key=secrets.token_hex(16);(self.folder/'simulation.key').write_text(key)
            devices=[];routes=[];reserved=[]
            listener=udp();reserved.append(listener);listen_port=listener.getsockname()[1]
            for n in range(1,count+1):
                module=Module(n,key,self.events);self.modules.append(module)
                identity='sim-'+str(n).zfill(2)
                devices.append({'id':identity,'name':'SIMULATED Drone '+str(n),'host':LOOPBACK,'port':module.http.server_port,'key_file':'simulation.key'})
                clients=[];apps=[]
                for label,access in [('control','control'),('monitor','monitor')]:
                    app=udp();apps.append(app);reserve=udp();reserved.append(reserve)
                    clients.append({'id':label,'host':LOOPBACK,'port':app.getsockname()[1],'reply_port':reserve.getsockname()[1],'access':access})
                self.apps.append(apps)
                routes.append({'device_id':identity,'module_port':module.sock.getsockname()[1],'clients':clients})
            config={'devices':devices,'routing':{'bind':LOOPBACK,'port':listen_port,'routes':routes}}
            # No caller-supplied config or destinations: every socket target is generated here.
            assert all(d['host']==LOOPBACK for d in devices)
            for sock in reserved:sock.close()
            self.path=self.folder/'simulation.json';self.path.write_text(json.dumps(config))
            self.manager=InventoryManager(self.path)
            for module in self.modules:module.destination=(LOOPBACK,listen_port)
            self.server=make_server(self.manager,dashboard_port,management=self.manager,read_only=True,simulation=True)
            self.server_thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.server_thread.start()
        except BaseException:
            self.close();raise

    def sample(self):
        for device in self.manager.fleet.devices:self.manager.fleet.poll(device)
        self.manager.health.update(self.manager.fleet.snapshot(),self.manager.updates.snapshot()['job'])
        return self.manager.health.snapshot()

    def checks(self):
        passed=[]
        wait_for(lambda:all(r['mavlink']['aircraft'] for r in self.manager.router.snapshot()['routes']))
        h=self.sample();assert len(h['devices'])==len(self.modules) and not h['alerts'],h['alerts']
        passed.append('Unique system IDs and fresh heartbeats on all routes')
        target=2
        request=packet(20,struct.pack('<hBB16s',-1,target+1,1,b'SYSID_THISMAV'),214)
        route=self.manager.router.snapshot()['routes'][target]
        self.apps[target][0].sendto(request,tuple(route['clients'][0]['reply_endpoint']))
        wait_for(lambda:request in self.modules[target].received)
        assert all(request not in m.received for i,m in enumerate(self.modules) if i!=target)
        passed.append('Targeted parameter request reaches only intended module')
        blocked=packet(20,struct.pack('<hBB16s',0,target+1,1,b'SIM_MONITOR'),214)
        self.apps[target][1].sendto(blocked,tuple(route['clients'][1]['reply_endpoint']))
        wait_for(lambda:self.manager.router.snapshot()['routes'][target]['clients'][1]['blocked_packets']>0)
        assert all(blocked not in m.received for m in self.modules)
        wait_for(lambda:self.apps[target][1].recvfrom(4096)[0] if socket_ready(self.apps[target][1]) else False)
        passed.append('Monitor-only request blocked while telemetry continues')
        self.modules[1].system=1
        wait_for(lambda:any(a['system_id']==1 for a in self.manager.router.snapshot()['routes'][1]['mavlink']['aircraft']))
        h=self.sample();assert sum(a['kind']=='duplicate_system_id' for a in h['alerts'])==2
        self.modules[1].system=2
        wait_for(lambda:not any(a['responding'] and a['system_id']==1 for a in self.manager.router.snapshot()['routes'][1]['mavlink']['aircraft']))
        self.sample();passed.append('Duplicate ID warning appears and clears after stale identity expires')
        self.modules[0].online=False
        h=self.sample();assert any(a['device_id']=='sim-01' and a['kind']=='offline' for a in h['alerts'])
        assert all(d['status']=='online' for d in h['devices'] if d['id']!='sim-01')
        self.modules[0].online=True
        h=self.sample();assert not any(a['device_id']=='sim-01' and a['kind']=='offline' for a in h['alerts'])
        assert any(e['device_id']=='sim-01' and e['kind']=='recovered' for e in h['events'])
        passed.append('Individual disconnect and recovery leave other modules online')
        updates=self.manager.updates;updates.interval=.05;updates.timeout=3;updates.stage(firmware_fixture())
        self.modules[1].reject_update=True
        updates.start({'image_id':updates.image['id'],'devices':['sim-01','sim-02','sim-03']})
        wait_for(lambda:not updates.busy,timeout=10)
        job=updates.snapshot()['job'];assert [d['state'] for d in job['devices']]==['confirmed','failed','skipped'],job
        assert self.events.index((1,'confirmed'))<self.events.index((2,'upload'))
        assert (3,'upload') not in self.events
        passed.append('Sequential firmware confirms device one, stops at failure, skips device three')
        return {'simulation':True,'loopback_only':True,'module_count':len(self.modules),'passed':passed}

    def close(self):
        if self.server:
            self.server.shutdown();self.server.server_close();self.server_thread.join()
        for module in self.modules:module.stop.set()
        for module in self.modules:module.worker.join()
        if self.manager:self.manager.close()
        for module in self.modules:module.close()
        for pair in self.apps:
            for app in pair:app.close()
        self.resources.close()


def socket_ready(sock):
    import select
    return bool(select.select([sock],[],[],0)[0])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count',type=int,default=10)
    parser.add_argument('--serve',action='store_true',help='Show a healthy simulated fleet until Ctrl+C; no checks or injected failures')
    parser.add_argument('--port',type=int,default=8091,help='Loopback dashboard port; 8090 is forbidden')
    args=parser.parse_args();sim=None
    try:
        sim=Simulation(args.count,args.port)
        print('SIMULATION ONLY: http://127.0.0.1:'+str(sim.server.server_port),flush=True)
        if args.serve:
            while True:time.sleep(1)
        else:print(json.dumps(sim.checks(),indent=2),flush=True)
    except KeyboardInterrupt:pass
    finally:
        if sim:sim.close()


if __name__=='__main__':main()
