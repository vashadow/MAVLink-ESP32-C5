#include <assert.h>
#include "text_valid.h"
#include "wifi_policy.h"

int main(void)
{
    assert(notes_text_valid((const unsigned char *)"hello\n\t\r",8));
    assert(notes_text_valid((const unsigned char *)"\xf0\x9f\x9a\x81",4));
    const unsigned char invalid[][4]={{0},{0xc0,0x80},{0xed,0xa0,0x80},{0xf4,0x90,0x80,0x80},{0xe2,0x82},{0x7f}};
    const unsigned lengths[]={1,2,3,4,2,1};
    for (unsigned i=0;i<sizeof(lengths)/sizeof(lengths[0]);i++) assert(!notes_text_valid(invalid[i],lengths[i]));
    assert(notes_text_valid(NULL,0));
    assert(!wifi_roam_better(-50,-30,-75,12));
    assert(!wifi_roam_better(-80,-71,-75,8));
    assert(!wifi_roam_better(-75,-65,-75,12));
    assert(wifi_roam_better(-75,-63,-75,12));
    assert(wifi_roam_better(-90,-70,-75,12));
    roam_candidate_t tracker={0};
    const uint8_t a[6]={1},b[6]={2};
    assert(!wifi_roam_confirm(&tracker,a));
    assert(!wifi_roam_confirm(&tracker,b));
    assert(wifi_roam_confirm(&tracker,b));
    tracker.observations=0;
    assert(!wifi_roam_confirm(&tracker,b));
    return 0;
}
