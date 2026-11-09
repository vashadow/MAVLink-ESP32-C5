#include "fc_control.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
// Packet fixtures supplied by pymavlink in the test runner, independent of encoder.
int main(int argc,char **argv)
{
    assert(argc==2);
    FILE *f=fopen(argv[1],"rb"); assert(f);
    unsigned char frames[4][280]; size_t sizes[4];
    for(unsigned i=0;i<4;i++) { unsigned char n[2]; assert(fread(n,1,2,f)==2); sizes[i]=n[0]+256*n[1]; assert(sizes[i]<=280); assert(fread(frames[i],1,sizes[i],f)==sizes[i]); }
    fclose(f);
    fc_control_t s={0}; unsigned char command[41];
    assert(fc_blocked(&s,0)); assert(!fc_reboot(&s,2,0,command));
    // Split frame, embedded magic bytes, CRC corruption and wrong target.
    fc_observe(&s,frames[0],4,100); assert(!s.seen);
    fc_observe(&s,frames[0]+4,sizes[0]-4,100); assert(s.seen && s.system==2 && !s.armed);
    assert(!fc_blocked(&s,100)); assert(!fc_reboot(&s,1,100,command));
    unsigned char bad[280]; memcpy(bad,frames[1],sizes[1]); bad[sizes[1]-1]^=1;
    fc_observe(&s,bad,sizes[1],100); assert(!s.armed);
    fc_observe(&s,frames[1],sizes[1],100); assert(s.armed && fc_blocked(&s,100));
    fc_observe(&s,frames[0],sizes[0],200); assert(!fc_blocked(&s,200));
    assert(fc_blocked(&s,3201));
    fc_observe(&s,frames[0],sizes[0],4000);
    fc_uplink(&s,frames[0],3); assert(fc_blocked(&s,4000));
    fc_uplink(&s,frames[0]+3,sizes[0]-3); assert(!fc_blocked(&s,4000));
    fc_observe(&s,frames[2],sizes[2],4000); assert(s.boot_seen && s.boot_ms==100000);
    assert(fc_reboot(&s,2,4000,command)==41); assert(s.active); assert(!fc_reboot(&s,2,4001,command));
    FILE *out=fopen("build/test-fc-command.bin","wb"); assert(out); assert(fwrite(command,1,41,out)==41); fclose(out);
    fc_observe(&s,frames[3],sizes[3],4100); assert(s.ack_seen && s.ack==0 && s.active);
    fc_tick(&s,7000); assert(s.gap);
    fc_observe(&s,frames[0],sizes[0],7100); assert(s.active); // Heartbeat alone is not proof.
    // Heartbeat recovery without a boot-time reset must time out.
    fc_control_t timed=s; fc_tick(&timed,64000); assert(!timed.active && strstr(timed.result,"Timed out"));
    fc_control_t conflict={0}; fc_observe(&conflict,frames[0],sizes[0],0);
    // Independent reset, conflicting-identity and signed fixtures.
    unsigned char sizebytes[2];
    f=fopen(argv[1],"rb"); assert(f); for(unsigned i=0;i<4;i++) fseek(f,2+sizes[i],SEEK_CUR);
    for(unsigned i=0;i<3;i++) {
        assert(fread(sizebytes,1,2,f)==2); unsigned n=sizebytes[0]+256*sizebytes[1]; assert(n<=280); assert(fread(bad,1,n,f)==n);
        if(i==0) { fc_observe(&s,bad,n,7200); assert(!s.active && strstr(s.result,"confirmed")); }
        if(i==1) { fc_observe(&conflict,bad,n,100); assert(conflict.ambiguous && fc_blocked(&conflict,100)); }
        if(i==2) { fc_control_t signed_fc={0}; fc_observe(&signed_fc,bad,n,100); assert(signed_fc.signed_link && fc_blocked(&signed_fc,100)); }
    }
    for(unsigned i=0;i<4;i++) {
        assert(fread(sizebytes,1,2,f)==2); unsigned n=sizebytes[0]+256*sizebytes[1]; assert(n<=280); assert(fread(bad,1,n,f)==n);
        fc_observe(&s,bad,n,18000);
        if(i==0) { assert(s.seen && !s.signed_link && !fc_blocked(&s,18000)); assert(fc_reboot(&s,2,18000,command)==41); }
        if(i==1) assert(s.active && !s.ack_seen); // ACK for another requesting component.
        if(i==2) assert(!s.active && s.ack==2 && strstr(s.result,"rejected"));
        if(i==3) assert(s.system==2 && !s.armed); // Unknown payload includes framing magic.
    }
    fclose(f);
    // Bounded parsing across arbitrary stream noise.
    memset(bad,0xfd,sizeof(bad)); for(unsigned i=0;i<2000;i++) fc_observe(&s,bad,sizeof(bad),8000);
    puts("FC control: CRC, framing, armed/stale/identity/signing guards, ACK, boot reset, timeout passed");
}
