# Stand-in for a VPN app: a local web proxy (7890), SOCKS proxy (7891) and proxy script (7892).
import socket, threading, struct
def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d: break
            b.sendall(d)
    except OSError: pass
    for s in (a, b):
        try: s.shutdown(2)
        except OSError: pass
def join(c, host, port, ok, kind):
    r = socket.create_connection((host, port), 15); r.settimeout(None); c.sendall(ok); open("proxy.log", "a").write(f"{kind} {host}\n")
    threading.Thread(target=pipe, args=(r, c), daemon=True).start(); pipe(c, r)
def web(c):
    b = b""
    while b"\r\n\r\n" not in b:
        d = c.recv(1)
        if not d: return
        b += d
    m, t, _ = b.split(b"\r\n")[0].decode().split(" ")
    if m != "CONNECT": c.sendall(b"HTTP/1.1 405 No\r\nContent-Length: 0\r\n\r\n"); c.close(); return
    h, p = t.rsplit(":", 1); join(c, h, int(p), b"HTTP/1.1 200 Connection established\r\n\r\n", "web")
def socks(c):
    n = c.recv(2)[1]; c.recv(n); c.sendall(b"\x05\x00"); v = c.recv(4); h = c.recv(c.recv(1)[0]).decode() if v[3] == 3 else socket.inet_ntoa(c.recv(4)); p = struct.unpack(">H", c.recv(2))[0]; join(c, h, p, b"\x05\x00\x00\x01\0\0\0\0\0\0", "socks")
def pac(c):
    c.recv(4096); b = b'function FindProxyForURL(u,h){return "PROXY 127.0.0.1:7890";}'; c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ns-proxy-autoconfig\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(b) + b); c.close()
def serve(port, f):
    s = socket.create_server(("127.0.0.1", port))
    while True:
        c, _ = s.accept(); threading.Thread(target=lambda c=c: safe(f, c), daemon=True).start()
def safe(f, c):
    try: f(c)
    except Exception as e:
        open("proxy.log", "a").write(f"error {e}\n"); c.close()
for a in ((7891, socks), (7892, pac)): threading.Thread(target=serve, args=a, daemon=True).start()
serve(7890, web)
