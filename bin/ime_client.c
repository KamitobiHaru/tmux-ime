/*
 * Tiny Unix-socket client for tmux-pinyin-bar.
 *
 * Usage: ime_client SOCKET command [args...]
 * Sends one line and waits for an "OK" reply.  Exits 2 if the daemon is not
 * reachable so the shell wrapper can start it and retry.
 */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc < 3) {
        return 64;
    }
    const char *sock = argv[1];
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(sock) >= sizeof(addr.sun_path)) {
        return 64;
    }
    strcpy(addr.sun_path, sock);

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        return 2;
    }
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        return 2;
    }
    struct timeval tv = {60, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    char line[2048];
    size_t len = 0;
    for (int i = 2; i < argc; ++i) {
        size_t n = strlen(argv[i]);
        if (len + n + 2 >= sizeof(line)) {
            close(fd);
            return 64;
        }
        if (i > 2) {
            line[len++] = ' ';
        }
        memcpy(line + len, argv[i], n);
        len += n;
    }
    line[len++] = '\n';

    size_t sent = 0;
    while (sent < len) {
        ssize_t n = write(fd, line + sent, len - sent);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) {
                continue;
            }
            close(fd);
            return 2;
        }
        sent += (size_t)n;
    }

    char reply[256];
    size_t got = 0;
    while (got + 1 < sizeof(reply)) {
        ssize_t n = read(fd, reply + got, sizeof(reply) - 1 - got);
        if (n <= 0) {
            break;
        }
        got += (size_t)n;
        if (memchr(reply, '\n', got)) {
            break;
        }
    }
    close(fd);
    reply[got] = '\0';
    return (got >= 2 && reply[0] == 'O' && reply[1] == 'K') ? 0 : 1;
}
