#include <stdio.h>
#include "test_check.h"

int main(void)
{
    int evaluated = 0;
    assert(++evaluated == 1);
    assert(evaluated == 1);
#ifdef EXPECT_FAILURE
    assert(evaluated == 2);
#endif
    puts("PASS: host checks evaluate and fail explicitly under NDEBUG");
    return 0;
}