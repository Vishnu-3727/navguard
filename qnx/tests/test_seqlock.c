/*
 * Unit test for ng_seqlock.h - atomic word-copy seqlock round trip.
 */

#include <string.h>
#include <stdint.h>

#include "ng_test.h"
#include "ng_seqlock.h"

typedef struct {
    ng_seqlock_t lock;
    uint32_t     a;
    uint32_t     b;
    uint64_t     c;
    int32_t      d;
} test_slot_t;

_Static_assert(sizeof(test_slot_t) % 4u == 0u, "test_slot_t must be multiple of 4 bytes");

static void test_write_read_round_trip(void)
{
    test_slot_t slot;
    test_slot_t src;
    test_slot_t dst;

    memset(&slot, 0, sizeof slot);
    memset(&src, 0, sizeof src);
    memset(&dst, 0, sizeof dst);
    ng_seq_init(&slot.lock);

    src.a = 0x11223344u;
    src.b = 0x55667788u;
    src.c = 0xAABBCCDDEEFF0011ull;
    src.d = -123456;

    ng_seq_write(&slot.lock, &slot, &src, sizeof src);

    NG_CHECK(ng_seq_read(&slot.lock, &dst, &slot, sizeof dst) == 1);
    NG_CHECK(dst.a == src.a);
    NG_CHECK(dst.b == src.b);
    NG_CHECK(dst.c == src.c);
    NG_CHECK(dst.d == src.d);
}

static void test_read_retries_on_active_writer(void)
{
    test_slot_t slot;
    test_slot_t dst;
    memset(&slot, 0, sizeof slot);
    memset(&dst, 0xAA, sizeof dst);
    ng_seq_init(&slot.lock);

    /* Simulate an active writer: odd sequence, no end. */
    ng_seq_write_begin(&slot.lock);
    NG_CHECK(ng_seq_read(&slot.lock, &dst, &slot, sizeof dst) == 0);
    ng_seq_write_end(&slot.lock);
}

static void test_multiple_updates(void)
{
    test_slot_t slot;
    test_slot_t src;
    test_slot_t dst;
    memset(&slot, 0, sizeof slot);
    ng_seq_init(&slot.lock);

    for (uint32_t i = 1; i <= 100; i++) {
        memset(&src, 0, sizeof src);
        src.a = i;
        src.b = i * 10u;
        src.c = ((uint64_t)i << 32) | i;
        src.d = (int32_t)i - 50;
        ng_seq_write(&slot.lock, &slot, &src, sizeof src);

        memset(&dst, 0, sizeof dst);
        NG_CHECK(ng_seq_read(&slot.lock, &dst, &slot, sizeof dst) == 1);
        NG_CHECK(dst.a == i);
        NG_CHECK(dst.b == i * 10u);
        NG_CHECK(dst.c == (((uint64_t)i << 32) | i));
        NG_CHECK(dst.d == ((int32_t)i - 50));
    }
}

int main(void)
{
    test_write_read_round_trip();
    test_read_retries_on_active_writer();
    test_multiple_updates();
    return ng_test_summary("test_seqlock");
}
