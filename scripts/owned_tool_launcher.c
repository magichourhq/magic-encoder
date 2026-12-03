/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Magic Hour
 */
#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <unistd.h>
#include <stdint.h>

static int fail(const char *message) {
    fprintf(stderr, "Magic Encoder media launcher: %s\n", message);
    return 125;
}
static int parse_pid(const char *text, pid_t *result) {
    char *end = NULL;
    if (!text || !*text) return 0;
    errno = 0;
    long value = strtol(text, &end, 10);
    if (errno || !end || *end || value <= 0 || value > INT_MAX) return 0;
    *result = (pid_t)value;
    return 1;
}
static int check_identity(pid_t pid, pid_t tid, const char *start) {
    char path[96], buffer[4096];
    if (!start || !*start) return 0;
    for (const char *digit = start; *digit; ++digit) if (*digit < '0' || *digit > '9') return 0;
    snprintf(path, sizeof(path), "/proc/%ld/task/%ld/stat", (long)pid, (long)tid);
    FILE *input = fopen(path, "re");
    if (!input) return 0;
    size_t length = fread(buffer, 1, sizeof(buffer)-1, input);
    int bad = ferror(input);
    fclose(input);
    if (bad || !length || length == sizeof(buffer)-1) return 0;
    buffer[length] = 0;
    char *end_comm = strrchr(buffer, ')');
    if (!end_comm || end_comm[1] != ' ') return 0;
    char *save = NULL;
    char *token = strtok_r(end_comm + 2, " ", &save);
    for (int field = 3; token; ++field, token = strtok_r(NULL, " ", &save)) {
        if (field == 3 && (token[0] == 'Z' || token[0] == 'X' || token[0] == 'x')) return 0;
        if (field == 22) return strcmp(token, start) == 0;
    }
    return 0;
}
int main(int argc, char **argv) {
    pid_t expected;
    char **tool_args = argv;
    const char *parent = getenv("MAGIC_ENCODER_EXPECTED_PARENT_PID");
    if (argc >= 2 && strcmp(argv[1], "--parent") == 0) {
        if (argc < 5 || strcmp(argv[3], "--") != 0) return fail("expected --parent PID -- /absolute/tool [args]");
        parent = argv[2];
        tool_args = argv + 4;
    }
    if (!parse_pid(parent, &expected)) return fail("expected parent PID is missing or invalid");
    if (!tool_args[0] || tool_args[0][0] != '/') return fail("tool path must be absolute");
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) != 0) return fail("cannot arm parent-death signal");
    if (getppid() != expected) return fail("owning parent exited before launch");
    pid_t creator;
    if (!parse_pid(getenv("MAGIC_ENCODER_EXPECTED_CREATOR_TID"), &creator)) return fail("creator TID is missing or invalid");
    if (!check_identity(expected, expected, getenv("MAGIC_ENCODER_EXPECTED_PARENT_START_TICKS"))) return fail("owning process identity changed");
    if (!check_identity(expected, creator, getenv("MAGIC_ENCODER_EXPECTED_CREATOR_START_TICKS"))) return fail("creating thread exited before launch");
    if (unsetenv("MAGIC_ENCODER_EXPECTED_PARENT_PID") != 0) return fail("cannot clear launcher environment");
    if (unsetenv("MAGIC_ENCODER_EXPECTED_CREATOR_TID") != 0 ||
        unsetenv("MAGIC_ENCODER_EXPECTED_PARENT_START_TICKS") != 0 ||
        unsetenv("MAGIC_ENCODER_EXPECTED_CREATOR_START_TICKS") != 0) return fail("cannot clear identity environment");
    execv(tool_args[0], tool_args);
    fprintf(stderr, "Magic Encoder media launcher: exec failed: %s\n", strerror(errno));
    return 126;
}
