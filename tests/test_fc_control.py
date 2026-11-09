"""Independent pymavlink fixtures and decoder; no network or aircraft access."""
from pathlib import Path
import struct
from pymavlink.dialects.v20 import common as mav

def fixtures(path):
    m=mav.MAVLink(None,srcSystem=2,srcComponent=1)
    def hb(armed=False):
        return m.heartbeat_encode(2,3,128 if armed else 0,0,3).pack(m)
    frames=[hb(),hb(True),m.system_time_encode(0,100000).pack(m),
            m.command_ack_encode(246,0,0,0,255,191).pack(m),
            m.system_time_encode(0,500).pack(m)]
    m.srcSystem=3
    frames.append(hb())
    m.srcSystem=2
    m.signing.secret_key=bytes(range(32))
    m.signing.sign_outgoing=True
    frames.append(hb())
    m.signing.sign_outgoing=False
    frames.extend([m.heartbeat_encode(2,3,0,0,3).pack(m,force_mavlink1=True),
                   m.command_ack_encode(246,0,0,0,255,190).pack(m),
                   m.command_ack_encode(246,2,0,0,255,191).pack(m),
                   m.statustext_encode(6,bytes([253,254])*20).pack(m)])
    Path(path).write_bytes(b''.join(struct.pack('<H',len(f))+f for f in frames))

def verify(path):
    m=mav.MAVLink(None)
    decoded=m.parse_buffer(Path(path).read_bytes())
    assert len(decoded)==1
    command=decoded[0]
    assert command.get_type()=='COMMAND_LONG'
    assert command.get_srcSystem()==255 and command.get_srcComponent()==191
    assert command.target_system==2 and command.target_component==1
    assert command.command==mav.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN
    assert command.param1==1 and command.confirmation==0
    assert all(getattr(command,'param'+str(n))==0 for n in range(2,8))
    print('pymavlink independently decoded reboot command, target, parameters and CRC')

if __name__=='__main__':
    import sys
    if sys.argv[1]=='fixtures': fixtures(sys.argv[2])
    else: verify(sys.argv[2])
