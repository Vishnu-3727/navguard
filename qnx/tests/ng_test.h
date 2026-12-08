#ifndef NG_TEST_H
#define NG_TEST_H

/*
 * Minimal assertion helpers for the host unit tests.
 * Every NG_CHECK that fails is counted and printed with file:line;
 * main() returns nonzero when any check failed.
 */

#include <stdio.h>

static int ng_test_checks = 0;
static int ng_test_failures = 0;

#define NG_CHECK(cond)                                                       \
    do {                                                                     \
        ng_test_checks++;                                                    \
        if (!(cond)) {                                                       \
            ng_test_failures++;                                              \
            fprintf(stderr, "%s:%d: NG_CHECK failed: %s\n",                  \
                    __FILE__, __LINE__, #cond);                              \
        }                                                                    \
    } while (0)

static int ng_test_summary(const char *name)
{
    printf("%s: %d checks, %d failures\n", name, ng_test_checks, ng_test_failures);
    return ng_test_failures == 0 ? 0 : 1;
}

#endif /* NG_TEST_H */
