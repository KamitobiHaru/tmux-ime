#!/usr/bin/env python3
"""Slow Python fallback for bin/ime_client.c (only used when cc is missing)."""
import socket
import sys


def main():
    if len(sys.argv) < 3:
        return 64
    path = sys.argv[1]
    line = (" ".join(sys.argv[2:]) + "\n").encode()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(path)
    except OSError:
        return 2
    try:
        s.sendall(line)
        data = b""
        while b"\n" not in data:
            chunk = s.recv(256)
            if not chunk:
                break
            data += chunk
    finally:
        s.close()
    return 0 if data.startswith(b"OK") else 1


if __name__ == "__main__":
    sys.exit(main())
