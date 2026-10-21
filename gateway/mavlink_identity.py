"""Bounded passive MAVLink v1/v2 HEARTBEAT observer; never changes relay bytes."""
import struct
import time
from fleet import utc_now

VEHICLES = {0:'Generic',1:'Fixed wing',2:'Quadrotor',3:'Coaxial',4:'Helicopter',6:'Ground station',
            10:'Rover',11:'Boat',12:'Submarine',13:'Hexarotor',14:'Octorotor',15:'Tricopter',19:'VTOL'}
AUTOPILOTS = {0:'Generic',3:'ArduPilot',8:'Invalid / non-autopilot',12:'PX4'}


def crc(data):
    value = 0xffff
    for byte in data:
        tmp = byte ^ (value & 255)
        tmp ^= (tmp << 4) & 255
        value = ((value >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xffff
    return value


class Heartbeats:
    def __init__(self):
        self.buffer = bytearray()
        self.aircraft = {}
        self.invalid_heartbeats = 0
        self.last_input = None

    def feed(self, data, now=None):
        now = time.monotonic() if now is None else now
        # Do not join a partial pre-disconnect frame to unrelated post-reconnect bytes.
        if self.last_input is not None and now-self.last_input > 5:
            self.buffer.clear()
        self.last_input = now
        self.buffer.extend(data)
        while self.buffer:
            if self.buffer[0] not in (0xfe,0xfd):
                del self.buffer[0]
                continue
            v2 = self.buffer[0] == 0xfd
            header = 10 if v2 else 6
            if len(self.buffer) < header:
                break
            length = self.buffer[1]
            signed = v2 and self.buffer[2] & 1
            total = header + length + 2 + (13 if signed else 0)
            if len(self.buffer) < total:
                break
            frame = bytes(self.buffer[:total])
            msgid = int.from_bytes(frame[7:10], 'little') if v2 else frame[5]
            if msgid == 0:
                valid = (not v2 or frame[2] & ~1 == 0) and (1 <= length <= 9 if v2 else length == 9)
                valid = valid and crc(frame[1:header+length] + b'\x32') == int.from_bytes(frame[header+length:header+length+2], 'little')
                if not valid:
                    self.invalid_heartbeats += 1
                    del self.buffer[0]
                    continue
                payload = frame[header:header+length].ljust(9,b'\0')
                custom, vehicle, autopilot, mode, state, version = struct.unpack('<IBBBBB',payload)
                sysid, compid = (frame[5],frame[6]) if v2 else (frame[3],frame[4])
                # Component 1 is the flight controller; GCS and auxiliary components
                # must not create false aircraft identities or duplicate warnings.
                if sysid and compid == 1 and vehicle != 6 and autopilot != 8 and version == 3:
                    if sysid not in self.aircraft and len(self.aircraft) >= 16:
                        oldest = min(self.aircraft,key=lambda x:self.aircraft[x]['seen'])
                        del self.aircraft[oldest]
                    self.aircraft[sysid] = {'system_id':sysid,'component_id':compid,'vehicle_type':vehicle,
                        'vehicle_name':VEHICLES.get(vehicle,'Type '+str(vehicle)), 'autopilot':autopilot,
                        'autopilot_name':AUTOPILOTS.get(autopilot,'Autopilot '+str(autopilot)),
                        'armed':bool(mode & 128),'base_mode':mode,'custom_mode':custom,'system_status':state,
                        'wire_version':2 if v2 else 1,'signed':bool(signed),'signature_verified':False,
                        'last_heartbeat':utc_now(),'seen':now}
            del self.buffer[:total]
        # A retained partial frame is at most 279 bytes, regardless of input noise.
        self.aircraft = {k:v for k,v in self.aircraft.items() if now-v['seen'] <= 60}

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        return {'aircraft':[dict({k:v for k,v in item.items() if k != 'seen'},
                                heartbeat_age_seconds=round(max(0,now-item['seen']),1),
                                responding=now-item['seen'] <= 5)
                            for _,item in sorted(self.aircraft.items())],
                'invalid_heartbeats':self.invalid_heartbeats}
