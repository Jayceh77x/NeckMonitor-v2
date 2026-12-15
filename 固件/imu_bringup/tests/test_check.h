#pragma once

#include <stdio.h>
#include <stdlib.h>

/* Always evaluate host-test conditions, including with NDEBUG. */
static void test_check_failed(const char *expression, const char *file, int line)
{
    fprintf(stderr, "CHECK FAILED: %s at %s:%d\n", expression, file, line);
    exit(1);
}

#undef assert
#define assert(condition) do { if (!(condition)) test_check_failed(#condition, __FILE__, __LINE__); } while (0)