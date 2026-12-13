/* C23 ASan + UBSan Host for Fermix Resilient ABI v1.0 -> v1.1 Hot-Upgrade Proof.
 *
 * Dynamically loads one or more libwidget.so paths via dlopen, allocates opaque
 * aligned storage using the library's runtime widget_size()/widget_align(),
 * exercises the full init/get/add/destroy lifecycle, frees storage, and proves
 * zero UB and zero memory leaks under -fsanitize=address,undefined.
 */
#include <assert.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t (*fn_abi_version_t)(void);
typedef uint64_t (*fn_size_t)(void);
typedef uint64_t (*fn_align_t)(void);
typedef void (*fn_init_into_t)(void *, int64_t, int64_t);
typedef int64_t (*fn_get_id_t)(void *);
typedef int64_t (*fn_get_score_t)(void *);
typedef int64_t (*fn_add_score_t)(void *, int64_t);
typedef void (*fn_destroy_in_place_t)(void *);
typedef int64_t (*fn_drop_count_t)(void);

static void *must_dlsym(void *handle, const char *name) {
    void *sym = dlsym(handle, name);
    if (sym == nullptr) {
        fprintf(stderr, "dlsym(%s) failed: %s\n", name, dlerror());
        exit(1);
    }
    return sym;
}

static void exercise_library(const char *so_path) {
    void *handle = dlopen(so_path, RTLD_NOW);
    if (handle == nullptr) {
        fprintf(stderr, "dlopen(%s) failed: %s\n", so_path, dlerror());
        exit(1);
    }

    fn_abi_version_t fn_abi_version = nullptr;
    fn_size_t fn_size = nullptr;
    fn_align_t fn_align = nullptr;
    fn_init_into_t fn_init_into = nullptr;
    fn_get_id_t fn_get_id = nullptr;
    fn_get_score_t fn_get_score = nullptr;
    fn_add_score_t fn_add_score = nullptr;
    fn_destroy_in_place_t fn_destroy_in_place = nullptr;
    fn_drop_count_t fn_drop_count = nullptr;

    void *s_abi = must_dlsym(handle, "widget_abi_version");
    void *s_size = must_dlsym(handle, "widget_size");
    void *s_align = must_dlsym(handle, "widget_align");
    void *s_init = must_dlsym(handle, "widget_init_into");
    void *s_get_id = must_dlsym(handle, "widget_get_id");
    void *s_get_score = must_dlsym(handle, "widget_get_score");
    void *s_add_score = must_dlsym(handle, "widget_add_score");
    void *s_destroy = must_dlsym(handle, "widget_destroy_in_place");
    void *s_drops = must_dlsym(handle, "widget_drop_count");

    memcpy(&fn_abi_version, &s_abi, sizeof(fn_abi_version));
    memcpy(&fn_size, &s_size, sizeof(fn_size));
    memcpy(&fn_align, &s_align, sizeof(fn_align));
    memcpy(&fn_init_into, &s_init, sizeof(fn_init_into));
    memcpy(&fn_get_id, &s_get_id, sizeof(fn_get_id));
    memcpy(&fn_get_score, &s_get_score, sizeof(fn_get_score));
    memcpy(&fn_add_score, &s_add_score, sizeof(fn_add_score));
    memcpy(&fn_destroy_in_place, &s_destroy, sizeof(fn_destroy_in_place));
    memcpy(&fn_drop_count, &s_drops, sizeof(fn_drop_count));

    const uint32_t abi = fn_abi_version();
    const uint64_t sz = fn_size();
    const uint64_t al = fn_align();

    assert(abi / 100u == 1u);
    assert(sz > 0u);
    assert(al > 0u && (al & (al - 1u)) == 0u);
    assert(fn_drop_count() == 0);

    /* aligned_alloc requires size to be a multiple of alignment. */
    const size_t alloc_size = (size_t)(((sz + al - 1u) / al) * al);
    void *storage = aligned_alloc((size_t)al, alloc_size);
    assert(storage != nullptr);
    memset(storage, 0, alloc_size);

    fn_init_into(storage, 42, 100);
    assert(fn_get_id(storage) == 42);
    assert(fn_get_score(storage) == 100);

    const int64_t updated = fn_add_score(storage, 15);
    assert(updated == 115);
    assert(fn_get_score(storage) == 115);

    fn_destroy_in_place(storage);
    const int64_t drops = fn_drop_count();
    assert(drops == 1);

    free(storage);

    if (dlclose(handle) != 0) {
        fprintf(stderr, "dlclose(%s) failed: %s\n", so_path, dlerror());
        exit(1);
    }

    printf(
        "C23 ASan+UBSan host OK: abi=v%u.%u size=%llu align=%llu score=%lld drops=%lld\n",
        abi / 100u,
        abi % 100u,
        (unsigned long long)sz,
        (unsigned long long)al,
        (long long)updated,
        (long long)drops
    );
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: %s <libwidget_v1.so> [libwidget_v1_1.so ...]\n", argv[0]);
        return 2;
    }

    for (int i = 1; i < argc; ++i) {
        exercise_library(argv[i]);
    }
    return 0;
}
