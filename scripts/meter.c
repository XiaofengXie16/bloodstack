// Small POSIX test helper to keep Python's resident set out of the child's high-water mark.
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;
static double elapsed(struct timespec a, struct timespec b) {
    return 1000.0 * (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) / 1e6;
}
int main(int argc, char **argv) {
    if (argc < 2) return 2;
    posix_spawn_file_actions_t actions;
    if (posix_spawn_file_actions_init(&actions) ||
        posix_spawn_file_actions_addopen(&actions, 0, "/dev/null", O_RDONLY, 0) ||
        posix_spawn_file_actions_addopen(&actions, 1, "/dev/null", O_WRONLY, 0)) return 3;
    struct timespec start, end;
    pid_t pid;
    if (clock_gettime(CLOCK_MONOTONIC, &start)) return 4;
    int err = posix_spawnp(&pid, argv[1], &actions, NULL, &argv[1], environ);
    if (err) { errno = err; perror(argv[1]); return 127; }
    struct rusage u;
    int status;
    pid_t result;
    do {
        result = wait4(pid, &status, 0, &u);
    } while (result == -1 && errno == EINTR);
    if (clock_gettime(CLOCK_MONOTONIC, &end) || result != pid) return 5;
    posix_spawn_file_actions_destroy(&actions);
    if (!WIFEXITED(status) || WEXITSTATUS(status)) return 6;
    double cpu = (u.ru_utime.tv_sec + u.ru_stime.tv_sec) * 1000.0 +
                 (u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1000.0;
#ifdef __APPLE__
    double rss = u.ru_maxrss / 1048576.0;
#else
    double rss = u.ru_maxrss / 1024.0;
#endif
    printf("%.6f %.6f %.6f\n", elapsed(start, end), cpu, rss);
    return 0;
}
