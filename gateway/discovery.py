"""Opt-in LAN discovery and authenticated one-time module pairing."""
import copy
import hashlib
import hmac
import http.client
import json
import re
import socket
import threading
import time
import uuid
from fleet import load_devices, utc_now

PORT=14620


def request_fields(data):
    if len(data)>384:raise ValueError('Discovery request too large')
    j=json.loads(data)
    if not isinstance(j,dict) or j.get('magic')!='MAVGW1':raise ValueError('Invalid request')
    for field,length in [('nonce',32),('mac',12)]:
        if not isinstance(j.get(field),str) or not re.fullmatch('[0-9a-f]{'+str(length)+'}',j[field]):raise ValueError('Invalid field')
    if j.get('gateway')!='' and (not isinstance(j.get('gateway'),str) or not re.fullmatch('[0-9a-f]{32}',j['gateway'])):raise ValueError('Invalid gateway')
    if type(j.get('local_port')) is not int or not 1024<=j['local_port']<=65535:raise ValueError('Invalid port')
    for field in ('device_name','hostname'):
        value=j.get(field,'')
        if value and (not isinstance(value,str) or not re.fullmatch(r'[A-Za-z](?:[A-Za-z0-9-]{0,30}[A-Za-z0-9])?',value)):
            raise ValueError('Invalid device name')
        if not isinstance(value,str):raise ValueError('Invalid device name')
    if j.get('hostname') and j.get('device_name') and j['hostname']!=j['device_name'].lower():
        raise ValueError('Inconsistent hostname')
    return j


def proof(key, nonce, mac, gateway, ip, port, local_port):
    text=f'MAVGW1|{nonce}|{mac}|{gateway}|{ip}|{port}|{local_port}'
    return hmac.new(key.encode(),text.encode(),hashlib.sha256).hexdigest()


class GatewayDiscovery:
    def __init__(self,manager):
        from inventory import atomic_json
        self.manager=manager;self.stop=threading.Event();self.lock=threading.RLock()
        identity=manager.private/'gateway-identity.json';self.pair_path=manager.private/'gateway-pairings.json'
        if not identity.exists():
            atomic_json(identity, {'id':uuid.uuid4().hex})
        try:
            saved_identity=json.loads(identity.read_text())
            self.gateway_id=saved_identity['id']
        except (ValueError,KeyError,TypeError):
            raise ValueError('Invalid saved gateway identity; restore its private backup.') from None
        if not isinstance(self.gateway_id,str) or not re.fullmatch('[0-9a-f]{32}',self.gateway_id):raise ValueError('Invalid saved gateway identity')
        try:
            self.pairs=json.loads(self.pair_path.read_text())
        except FileNotFoundError:
            self.pairs={}
        except ValueError:
            raise ValueError('Invalid saved gateway pairings; restore their private backup.') from None
        if not isinstance(self.pairs,dict) or any(not isinstance(k,str) or not isinstance(v,str) or not re.fullmatch('[0-9a-f]{12}',v) for k,v in self.pairs.items()):
            raise ValueError('Invalid saved gateway pairings; restore their private backup.')
        self.candidates={};self.running=False;self.error=None;self.sock=None
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    def snapshot(self):
        with self.lock:
            return {'gateway_id':self.gateway_id,'port':PORT,'running':self.running,'error':self.error,
                    'enabled':self.manager.active.get('discovery',{}).get('enabled',False),
                    'pairings':copy.deepcopy(self.pairs),'candidates':[{k:x for k,x in v.items() if k!='_time'} for v in self.candidates.values() if time.monotonic()-v['_time']<120]}

    def enable(self,enabled):
        from inventory import atomic_json, InventoryError, ConflictError, read_json
        if type(enabled) is not bool:raise InventoryError('Choose enabled or disabled.')
        with self.manager.lock:
            self.manager._require_open()
            if self.manager.updates.busy:raise ConflictError('Wait for the firmware job before changing discovery.')
            bind=(self.manager.routing_config or {}).get('bind')
            if enabled and (not bind or bind=='0.0.0.0'):raise InventoryError('Set a specific gateway LAN IPv4 in routing first.')
            if enabled and not self.running:
                probe=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                try:probe.bind(('0.0.0.0' if bind!='127.0.0.1' else bind,PORT))
                except OSError:raise InventoryError('Discovery port 14620 is unavailable.') from None
                finally:probe.close()
            draft=read_json(self.manager.draft_path)
            old_draft=copy.deepcopy(draft);next_active=copy.deepcopy(self.manager.active)
            next_active['discovery']={'enabled':enabled};draft['discovery']={'enabled':enabled}
            atomic_json(self.manager.draft_path,draft)
            try:atomic_json(self.manager.path,next_active)
            except OSError:
                atomic_json(self.manager.draft_path,old_draft);raise
            self.manager.active=next_active
            return self.snapshot()

    def pair(self,identity,unpair=False):
        from inventory import atomic_json,InventoryError,ConflictError
        with self.manager.lock:
            self.manager._require_open()
            if self.manager.updates.busy:raise ConflictError('Wait for the firmware job before pairing.')
            if not unpair and not self.manager.active.get('discovery',{}).get('enabled'):raise InventoryError('Enable gateway discovery first.')
            device=next((d for d in load_devices(self.manager.path) if d['id']==identity),None)
            if not device:raise InventoryError('Choose a registered active device.')
            if not unpair and (self.manager.routing_config or {}).get('port',0)<1024:
                raise InventoryError('Use a gateway telemetry port of at least 1024 before pairing.')
            if not unpair and not any(r['device_id']==identity for r in (self.manager.routing_config or {}).get('routes',[])):
                raise InventoryError('Configure a UDP route for this module before pairing.')
            conn=http.client.HTTPConnection(device['host'],device['port'],timeout=5)
            try:
                conn.request('GET','/api/status',headers={'X-Bridge-Key':device['_key']})
                response=conn.getresponse();raw=response.read(16385)
                if response.status!=200 or len(raw)>16384:raise InventoryError('Telemetry device status unavailable or credentials rejected.')
                status=json.loads(raw)
                if not isinstance(status,dict):raise InventoryError('Invalid module status.')
                mac=status.get('module_mac')
                if status.get('reboot_pending') is True or status.get('firmware_pending_verify') is True:
                    raise InventoryError('Wait for the telemetry device reboot and firmware confirmation before pairing.')
                if not isinstance(mac,str) or not re.fullmatch('[0-9a-f]{12}',mac):raise InventoryError('Upgrade this telemetry device to discovery-capable firmware first.')
                if not unpair:
                    route=next(r for r in self.manager.routing_config['routes'] if r['device_id']==identity)
                    if route['peer'][1]!=status.get('local_port'):
                        raise InventoryError('Set the Inventory telemetry device UDP port to the announced telemetry device receive port before pairing.')
                with self.lock:
                    if not unpair and any(value==mac and key!=identity for key,value in self.pairs.items()):raise InventoryError('Telemetry device is already assigned to another inventory entry.')
                    # Persist the approved mapping before the module restarts and queries us.
                    previous=dict(self.pairs)
                    if unpair:self.pairs.pop(identity,None)
                    else:self.pairs[identity]=mac
                    atomic_json(self.pair_path,self.pairs)
                payload=json.dumps({'enabled':not unpair,'gateway':'' if unpair else self.gateway_id})
                conn.request('POST','/api/gateway',payload,{'X-Bridge-Key':device['_key'],'Content-Type':'application/json'})
                response=conn.getresponse();response.read(1024)
                if response.status!=200:
                    with self.lock:self.pairs=previous;atomic_json(self.pair_path,self.pairs)
                    raise InventoryError('Telemetry device rejected pairing. Check its firmware and status.')
            except (OSError,http.client.HTTPException,ValueError) as error:
                if isinstance(error,InventoryError):raise
                raise InventoryError('Pairing outcome is unconfirmed. Check telemetry device status before retrying.') from None
            finally:conn.close()
            with self.manager.health.lock:
                self.manager.health._event(identity,'gateway_unpaired' if unpair else 'gateway_paired','info','Manual routing restored.' if unpair else 'Gateway pairing saved; telemetry device restarting.')
            return {'reboot_requested':True,'gateway_id':self.gateway_id}

    def response(self,data,source):
        j=request_fields(data)
        with self.lock:
            self.candidates[j['mac']]={'mac':j['mac'],'device_name':j.get('device_name',''),'hostname':j.get('hostname',''),'host':source[0],'local_port':j['local_port'],'last_seen':utc_now(),'_time':time.monotonic()}
            if len(self.candidates)>100:del self.candidates[min(self.candidates,key=lambda x:self.candidates[x]['_time'])]
            identity=next((k for k,v in self.pairs.items() if v==j['mac']),None)
        if j['gateway']!=self.gateway_id or not identity:return None
        with self.manager.lock:
            devices=load_devices(self.manager.path)
            config=copy.deepcopy(self.manager.routing_config)
        if not config:return None
        device=next((d for d in devices if d['id']==identity and d['host']==source[0]),None)
        route=next((r for r in config['routes'] if r['device_id']==identity and r['peer'][1]==j['local_port']),None)
        if not device or not route:return None
        ip=config['bind'];port=config['port']
        return json.dumps({'magic':'MAVGW1','nonce':j['nonce'],'gateway':self.gateway_id,'ip':ip,'port':port,
                           'hmac':proof(device['_key'],j['nonce'],j['mac'],self.gateway_id,ip,port,j['local_port'])}).encode()

    def run(self):
        current=None;window=time.monotonic();received=0
        try:
            while not self.stop.is_set():
                with self.manager.lock:
                    enabled=self.manager.active.get('discovery',{}).get('enabled',False)
                    address=(self.manager.routing_config or {}).get('bind')
                target=(('127.0.0.1' if address=='127.0.0.1' else '0.0.0.0'),PORT) if enabled and address and address!='0.0.0.0' else None
                if target!=current:
                    if self.sock:self.sock.close();self.sock=None
                    self.running=False;current=None
                    if target:
                        try:
                            self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                            self.sock.bind(target);self.sock.settimeout(.5);current=target;self.running=True;self.error=None
                        except OSError:
                            if self.sock:self.sock.close();self.sock=None
                            self.error='Discovery listener unavailable; manual routing remains configured.'
                if not self.sock:self.stop.wait(.5);continue
                try:
                    data,source=self.sock.recvfrom(513)
                    if time.monotonic()-window>=1:window=time.monotonic();received=0
                    received+=1
                    if received>100:continue
                    with self.manager.lock:
                        if not self.manager.active.get('discovery',{}).get('enabled',False):continue
                    answer=self.response(data,source)
                    if answer:self.sock.sendto(answer,source)
                except (OSError,ValueError,TypeError,KeyError):pass
        finally:
            if self.sock:self.sock.close()
            self.running=False

    def close(self):
        self.stop.set();self.thread.join(timeout=6)
