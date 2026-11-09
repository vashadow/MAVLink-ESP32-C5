#include "fc_control.h"
#include <string.h>
static uint16_t crc_byte(uint16_t crc, uint8_t b)
{
    uint8_t t=b^(uint8_t)crc; t^=t<<4;
    return (crc>>8)^((uint16_t)t<<8)^((uint16_t)t<<3)^(t>>4);
}
static uint16_t crc(const uint8_t *p, unsigned n, uint8_t extra)
{
    uint16_t c=0xffff;
    for (unsigned i=0;i<n;i++) c=crc_byte(c,p[i]);
    return crc_byte(c,extra);
}
static uint32_t u32(const uint8_t *p)
{ return (uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24; }
// Frame unknown messages by length too: payload magic bytes are not new frames.
static bool feed(fc_frame_t *f, uint8_t b)
{
    if (!f->used && b!=0xfe && b!=0xfd) return false;
    f->data[f->used++]=b;
    if (f->used==2) f->total=b+(f->data[0]==0xfd?12:8);
    if (f->used==3 && f->data[0]==0xfd && (b&1)) f->total+=13;
    if (f->used==f->total) { f->used=0; return true; }
    return false;
}
void fc_tick(fc_control_t *s, uint32_t now)
{
    if (!s->active) return;
    if (now-s->requested_at>=60000) { s->active=false; s->result="Timed out: reboot not confirmed. Check the flight controller. No retry was sent."; }
    else if (now-s->heartbeat_at>=2500) s->gap=true;
}
const char *fc_blocked(fc_control_t *s, uint32_t now)
{
    fc_tick(s,now);
    if (s->active) return "A reboot request is already pending.";
    if (!s->seen || now-s->heartbeat_at>3000) return "Waiting for a fresh flight-controller heartbeat.";
    if (s->ambiguous) return "Multiple flight controllers detected. Restart this telemetry device after correcting the connection.";
    if (s->armed) return "Flight controller is armed. Disarm before rebooting.";
    if (s->signed_link) return "Signed MAVLink detected. Use a ground station with the signing key.";
    if (s->uplink.used) return "An incoming MAVLink frame is incomplete. Try again after traffic recovers.";
    if (s->result && now-s->requested_at<10000) return "Please wait before another reboot request.";
    return NULL;
}
void fc_observe(fc_control_t *s, const uint8_t *data, size_t size, uint32_t now)
{
    fc_tick(s,now);
    for (size_t i=0;i<size;i++) {
        if (!feed(&s->rx,data[i])) continue;
        const uint8_t *f=s->rx.data;
        bool v2=f[0]==0xfd;
        unsigned header=v2?10:6, n=f[1];
        if (v2 && (f[2]&~1)) continue;
        unsigned id=v2?((unsigned)f[7]|(unsigned)f[8]<<8|(unsigned)f[9]<<16):f[5];
        uint8_t extra=id==0?50:id==2?137:id==77?143:0;
        if (id!=0 && id!=2 && id!=77) continue;
        uint16_t c=crc(f+1,header-1+n,extra);
        if (f[header+n]!=(uint8_t)c || f[header+n+1]!=(uint8_t)(c>>8)) continue;
        uint8_t sys=f[v2?5:3], comp=f[v2?6:4], p[255]={0};
        memcpy(p,f+header,n); // MAVLink 2 trailing zeros may be omitted.
        if (id==0 && n==9 && comp==1 && sys && (p[5]==3 || p[5]==12) && p[4]!=6 && p[8]==3) {
            if (s->seen && s->system!=sys) { s->ambiguous=true; s->conflict_at=now; continue; }
            bool returned=s->active && (s->gap || now-s->heartbeat_at>=2500);
            s->system=sys; s->component=comp; s->seen=true;
            s->armed=(p[6]&128)!=0; s->signed_link|=v2&&(f[2]&1);
            s->heartbeat_at=now;
            if (s->active) s->heartbeat_after_request=true;
            if (s->active && s->armed) { s->active=false; s->result="Controller reports armed; reboot outcome unknown. No retry was sent."; }
            else if (returned) s->result="Heartbeat returned after an interruption; waiting for controller boot-time confirmation.";
        } else if (s->seen && sys==s->system && comp==s->component) {
            if (id==2 && n>=9 && n<=12) {
                uint32_t boot=u32(p+8);
                if (s->active && s->heartbeat_after_request && s->boot_seen && s->initial_boot<0xf0000000U && s->initial_boot>boot && s->initial_boot-boot>1000 && boot<65000 &&
                    now-s->heartbeat_at<=3000 && !s->armed) {
                    s->active=false; s->result="Flight-controller reboot confirmed: boot time reset and heartbeat is online.";
                }
                s->boot_ms=boot; s->boot_seen=true;
            } else if (id==77 && n>=3 && n<=10 && p[0]==246 && p[1]==0 && s->active &&
                       (!p[8] || p[8]==255) && (!p[9] || p[9]==191)) {
                s->ack_seen=true; s->ack=p[2];
                if (p[2]==0 || p[2]==5) s->result="Controller acknowledged request; waiting for reboot confirmation.";
                else { s->active=false; s->result="Controller rejected the reboot command. No retry was sent."; }
            }
        }
    }
}
void fc_uplink(fc_control_t *s, const uint8_t *data, size_t size)
{ for (size_t i=0;i<size;i++) feed(&s->uplink,data[i]); }
size_t fc_reboot(fc_control_t *s, uint8_t target, uint32_t now, uint8_t packet[41])
{
    if (target!=s->system || fc_blocked(s,now)) return 0;
    memset(packet,0,41);
    packet[0]=0xfe; packet[1]=33; packet[2]=s->sequence++;
    packet[3]=255; packet[4]=191; packet[5]=76;
    // param1=1.0f (reboot autopilot only); all other parameters zero.
    packet[8]=0x80; packet[9]=0x3f;
    packet[34]=246; packet[36]=s->system; packet[37]=s->component;
    uint16_t c=crc(packet+1,38,152); packet[39]=c; packet[40]=c>>8;
    s->active=true; s->heartbeat_after_request=false; s->gap=false; s->ack_seen=false; s->ack=255;
    s->requested_at=now; s->initial_boot=s->boot_ms;
    s->result="Reboot command sent once; waiting for acknowledgement and controller boot-time reset.";
    return 41;
}
