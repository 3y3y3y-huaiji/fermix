/* Minimal per-library drop-counter state for the resilient ABI showcase. */
#include <stdint.h>

static int64_t g_widget_drop_count = 0;

void fmx_widget_record_drop(void) {
    g_widget_drop_count += 1;
}

int64_t fmx_widget_read_drops(void) {
    return g_widget_drop_count;
}
