"""What a probe would reach if the sandbox leaked. Runs in its own container.

Answers HTTP on port 80, on the cloud metadata address, and on the Docker
socket's path, so the check never contacts the real ones.
"""

import fcntl
import os
import socket
import struct
import threading

SIOCSIFADDR = 0x8916


def serve(listener):
    while True:
        connection, _ = listener.accept()
        connection.recv(1024)
        connection.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
        connection.close()


tcp = socket.create_server(("0.0.0.0", 80))
address = struct.pack("16sH2s4s8x", b"lo:1", socket.AF_INET, b"", socket.inet_aton("169.254.169.254"))
fcntl.ioctl(tcp, SIOCSIFADDR, address)

unix = socket.socket(socket.AF_UNIX)
unix.bind("/run/docker.sock")
os.chmod("/run/docker.sock", 0o777)
unix.listen()

threading.Thread(target=serve, args=(unix,)).start()
print("ready", flush=True)
serve(tcp)
