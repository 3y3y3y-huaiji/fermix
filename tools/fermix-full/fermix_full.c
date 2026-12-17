/*
 * fermix-full — unified CLI dispatcher for the all-in-one Fermix bundle.
 *
 * The bundle embeds the stripped core compiler and sibling tools; this
 * launcher selects the matching payload and runs it with the remaining
 * arguments:
 *
 *   check / emit / ...  -> core fermix compiler
 *   fmt ...             -> fermix-fmt
 *   lsp ...             -> fermix-lsp
 *   native ...          -> fermix-native
 *
 * Payload symbols are provided by the generated fermix_full_payloads.c.
 */

#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#include "fermix_full_payloads.h"

typedef struct {
    const char *name;
    const unsigned char *data;
    unsigned long len;
} FermixPayload;

static const FermixPayload PAYLOADS[] = {
    {"fermix", fermix_full_payload_fermix, FERMIX_FULL_PAYLOAD_FERMIX_LEN},
    {"fermix-fmt", fermix_full_payload_fermix_fmt,
     FERMIX_FULL_PAYLOAD_FERMIX_FMT_LEN},
    {"fermix-lsp", fermix_full_payload_fermix_lsp,
     FERMIX_FULL_PAYLOAD_FERMIX_LSP_LEN},
    {"fermix-native", fermix_full_payload_fermix_native,
     FERMIX_FULL_PAYLOAD_FERMIX_NATIVE_LEN},
};

enum {
    PAYLOAD_CORE = 0,
    PAYLOAD_FMT = 1,
    PAYLOAD_LSP = 2,
    PAYLOAD_NATIVE = 3,
};

static void print_usage(FILE *out) {
    fputs(
        "fermix-full — unified Fermix compiler, formatter, LSP and native backend bundle\n"
        "\n"
        "Usage:\n"
        "  fermix-full <command> [args...]\n"
        "\n"
        "Core compiler (check / emit / emit-lean / emit-fmxi / emit-core / emit-fcore-v2 / emit-tv /\n"
        "build / run / test / export-h / bindgen-rust / cache / version):\n"
        "  fermix-full check [--format=json] <file.fmx>\n"
        "  fermix-full emit [options] <file.fmx> <out_prefix>\n"
        "\n"
        "Standalone tools:\n"
        "  fermix-full fmt [--check] [--write|-w] [file.fmx]\n"
        "  fermix-full lsp [--stdio]\n"
        "  fermix-full native [--O0|--O2] [<in.fcore>|-] -o <out_elf>\n"
        "\n"
        "Options:\n"
        "  -h, --help     Show this help message\n"
        "  --version      Print core compiler version\n",
        out);
}

static int write_all(int fd, const unsigned char *data, unsigned long len) {
    unsigned long off = 0;
    while (off < len) {
        size_t chunk = (len - off) > 65536UL ? 65536UL : (size_t)(len - off);
        ssize_t n = write(fd, data + off, chunk);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            return -1;
        }
        off += (unsigned long)n;
    }
    return 0;
}

static int run_payload(int payload_idx, int first_arg, int argc, char **argv) {
    const FermixPayload *payload = &PAYLOADS[payload_idx];
    const char *tmpdir = getenv("TMPDIR");
    if (tmpdir == NULL || tmpdir[0] == '\0') {
        tmpdir = "/tmp";
    }
    char template_path[4096];
    int written = snprintf(template_path, sizeof(template_path), "%s/fermix-full-XXXXXX",
                           tmpdir);
    if (written < 0 || (size_t)written >= sizeof(template_path)) {
        fprintf(stderr, "fermix-full: temporary directory path is too long\n");
        return 1;
    }

    int fd = mkstemp(template_path);
    if (fd < 0) {
        fprintf(stderr, "fermix-full: failed to create temporary file in %s: %s\n", tmpdir,
                strerror(errno));
        return 1;
    }
    if (write_all(fd, payload->data, payload->len) != 0 || fchmod(fd, 0700) != 0 ||
        close(fd) != 0) {
        fprintf(stderr, "fermix-full: failed to stage payload '%s': %s\n", payload->name,
                strerror(errno));
        unlink(template_path);
        return 1;
    }

    int child_argc = 1 + (argc - first_arg);
    char **child_argv = calloc((size_t)child_argc + 1, sizeof(char *));
    if (child_argv == NULL) {
        fprintf(stderr, "fermix-full: out of memory\n");
        unlink(template_path);
        return 1;
    }
    child_argv[0] = (char *)payload->name;
    for (int i = first_arg; i < argc; i++) {
        child_argv[i - first_arg + 1] = argv[i];
    }
    child_argv[child_argc] = NULL;

    pid_t pid = fork();
    if (pid < 0) {
        fprintf(stderr, "fermix-full: fork failed: %s\n", strerror(errno));
        free(child_argv);
        unlink(template_path);
        return 1;
    }
    if (pid == 0) {
        execv(template_path, child_argv);
        fprintf(stderr, "fermix-full: failed to execute payload '%s': %s\n", payload->name,
                strerror(errno));
        _exit(127);
    }

    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) {
            fprintf(stderr, "fermix-full: waitpid failed: %s\n", strerror(errno));
            free(child_argv);
            unlink(template_path);
            return 1;
        }
    }
    free(child_argv);
    unlink(template_path);
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    if (WIFSIGNALED(status)) {
        return 128 + WTERMSIG(status);
    }
    return 1;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        print_usage(stderr);
        return 2;
    }
    const char *cmd = argv[1];
    if (strcmp(cmd, "fmt") == 0) {
        return run_payload(PAYLOAD_FMT, 2, argc, argv);
    }
    if (strcmp(cmd, "lsp") == 0) {
        return run_payload(PAYLOAD_LSP, 2, argc, argv);
    }
    if (strcmp(cmd, "native") == 0) {
        return run_payload(PAYLOAD_NATIVE, 2, argc, argv);
    }
    if (argc == 2 && (strcmp(cmd, "help") == 0 || strcmp(cmd, "--help") == 0 ||
                      strcmp(cmd, "-h") == 0)) {
        print_usage(stdout);
        return 0;
    }
    return run_payload(PAYLOAD_CORE, 1, argc, argv);
}
