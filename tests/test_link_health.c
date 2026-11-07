#include <assert.h>
#include <stdint.h>
#include "link_health.h"

int main(void)
{
    assert(link_rate(1500, 500, 2000) == 500);
    assert(link_rate(7, UINT32_MAX - 2, 1000) == 10);
    assert(link_rate(20, 20, 1000) == 0);
    assert(link_rate(10, 0, 0) == 0);
    assert((uint32_t)(5u - (UINT32_MAX - 4)) == 10);
    return 0;
}
