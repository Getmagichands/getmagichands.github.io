// Magic Hands for Mac: a tiny app that starts the Magic Hands agent.
// macOS names privacy permissions after the app that asks, so with this launcher the
// Screen Recording and Accessibility lists say "Magic Hands" instead of "Python".
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static pid_t child = 0;
static void forward(int sig) { if (child > 0) kill(child, sig); }

int main(int argc, char **argv) {
    char exe[PATH_MAX], self[PATH_MAX], dir[PATH_MAX];
    uint32_t n = sizeof exe;
    if (_NSGetExecutablePath(exe, &n) != 0 || !realpath(exe, self)) {
        fprintf(stderr, "Magic Hands: cannot find the app\n");
        return 1;
    }
    // self is <dir>/Magic Hands.app/Contents/MacOS/MagicHands
    strncpy(dir, self, sizeof dir - 1);
    dir[sizeof dir - 1] = 0;
    for (int i = 0; i < 4; i++) {
        char *s = strrchr(dir, '/');
        if (!s) return 1;
        *s = 0;
    }
    const char *svc = getenv("XPC_SERVICE_NAME");
    if (svc && strncmp(svc, "application.", 12) == 0 && argc == 1) {
        // Opened from Finder, or by the Mac's "Quit & Reopen" button after a permission change:
        // restart the background copy instead of running a second one.
        char target[96];
        snprintf(target, sizeof target, "gui/%d/com.magichands.agent", (int)getuid());
        char *args[] = {"/bin/launchctl", "kickstart", "-k", target, NULL};
        pid_t p;
        if (posix_spawn(&p, args[0], NULL, NULL, args, environ) == 0) waitpid(p, NULL, 0);
        return 0;
    }
    char py[PATH_MAX], script[PATH_MAX];
    snprintf(py, sizeof py, "%s/venv/bin/python", dir);
    snprintf(script, sizeof script, "%s/magic_hands_agent.py", dir);
    char **args = calloc((size_t)argc + 3, sizeof(char *));
    if (!args) return 1;
    args[0] = py;
    args[1] = script;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];
    setenv("MH_APP", self, 1);
    signal(SIGTERM, forward);
    signal(SIGINT, forward);
    signal(SIGHUP, forward);
    int rc = posix_spawn(&child, py, NULL, NULL, args, environ);
    if (rc != 0) {
        fprintf(stderr, "Magic Hands: cannot start %s: %s\n", py, strerror(rc));
        return 1;
    }
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        if (errno != EINTR) return 1;
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
