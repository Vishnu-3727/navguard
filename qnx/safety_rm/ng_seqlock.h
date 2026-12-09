#ifndef NG_SEQLOCK_H
#define NG_SEQLOCK_H

/*
 * Single-writer seqlock for a fixed-size slot. Portable C11, header-only.
 *
 * Each slot MUST have exactly one writer thread. Readers never block and never
 * spin forever: ng_seq_read retries at most 8 times and returns 0 if the
 * writer stayed active, so the caller can keep its previous snapshot.
 */

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define NG_SEQLOCK_MAX_RETRIES 8u

typedef struct {
    _Atomic uint32_t seq;
} ng_seqlock_t;

static inline void ng_seq_init(ng_seqlock_t *l)
{
    atomic_init(&l->seq, 0u);
}

static inline void ng_seq_write_begin(ng_seqlock_t *l)
{
    uint32_t s = atomic_load_explicit(&l->seq, memory_order_relaxed);
    atomic_store_explicit(&l->seq, s + 1u, memory_order_relaxed);
    /* Ensure payload writes cannot be reordered before the odd sequence store. */
    atomic_thread_fence(memory_order_release);
}

static inline void ng_seq_write_end(ng_seqlock_t *l)
{
    uint32_t s = atomic_load_explicit(&l->seq, memory_order_relaxed);
    atomic_store_explicit(&l->seq, s + 1u, memory_order_release);
}

/*
 * Copy n bytes from src to dst under seqlock l.
 * Retries at most NG_SEQLOCK_MAX_RETRIES times while the writer is active (seq
 * odd) or seq changed across the copy.
 * Returns 1 on a consistent copy and 0 if it gave up (dst may be partially
 * overwritten on failure; pass a temporary buffer and keep the previous
 * snapshot when 0 is returned).
 */
static inline int ng_seq_read(const ng_seqlock_t *l, void *dst,
                              const void *src, size_t n)
{
    /* C11 atomic_load_explicit takes non-const volatile A* on some toolchains. */
    _Atomic uint32_t *seqp = (_Atomic uint32_t *)(uintptr_t)&l->seq;

    for (unsigned attempt = 0u; attempt < NG_SEQLOCK_MAX_RETRIES; attempt++) {
        uint32_t s1 = atomic_load_explicit(seqp, memory_order_acquire);
        if ((s1 & 1u) != 0u)
            continue;

        memcpy(dst, src, n);

        /* Order the payload reads before the closing sequence load. */
        atomic_thread_fence(memory_order_acquire);
        uint32_t s2 = atomic_load_explicit(seqp, memory_order_relaxed);
        if (s1 == s2)
            return 1;
    }
    return 0;
}

#endif /* NG_SEQLOCK_H */
