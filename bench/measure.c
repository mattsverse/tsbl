// Linux wait4 reports peak resident memory in KiB. Keep the parent small so
// Python's heap is not included in the child's pre-exec high-water mark.
#define _GNU_SOURCE
#include <stdio.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static double ms(struct timeval t) {
    return 1000.0 * t.tv_sec + t.tv_usec / 1000.0;
}

int main(int argc, char **argv) {
    if (argc < 2) return 125;
    struct timespec start, end;
    struct rusage usage;
    int status;
    clock_gettime(CLOCK_MONOTONIC, &start);
    pid_t pid = fork();
    if (pid < 0) return 125;
    if (pid == 0) {
        if (dup2(STDOUT_FILENO, STDERR_FILENO) == -1) _exit(126);
        execv(argv[1], argv + 1);
        _exit(127);
    }
    if (wait4(pid, &status, 0, &usage) < 0) return 125;
    clock_gettime(CLOCK_MONOTONIC, &end);
    double wall = (end.tv_sec-start.tv_sec)*1000.0 + (end.tv_nsec-start.tv_nsec)/1e6;
    fprintf(stderr, "%.6f %.3f %ld\n", wall, ms(usage.ru_utime)+ms(usage.ru_stime), usage.ru_maxrss);
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
