#!/usr/bin/env python3
"""The board's own name on this Mac: http://tickets.local, with no port and no admin password.

macOS only. Two things make it work, and both end with the board:

  the name   is given to macOS's own name service (Bonjour) for this machine only, so nothing is
             announced on the network and no file such as /etc/hosts is changed;
  the port   80 is opened on the loopback interface only. macOS lets any program open it for every
             address at once (not for one address), so the socket is tied to the loopback interface
             and a caller from anywhere else is dropped. It is an IPv6 socket, so a web server that
             already has port 80 on 127.0.0.1 keeps it.

What works is found out by asking: the name is used only once this very board answers on it. With
port 80 taken the address is http://tickets.local:4777, and http://localhost:4777 always works.

TICKETS_BOARD_NAME sets another name ending in .local, or none when it is empty. A board on another
port has no name unless it is set, so a scratch copy never takes the real board's.
"""
import ctypes
import json
import os
import re
import select
import socket
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

DEFAULT = "tickets.local"
VALID = re.compile(r"^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?\.local$")
LOCAL_ONLY = 0xFFFFFFFF   # kDNSServiceInterfaceIndexLocalOnly: this machine, never the network
UNIQUE = 0x20             # kDNSServiceFlagsUnique
IPV6_BOUND_IF = 125       # <netinet6/in6.h>: the socket takes connections from this interface only
# Both kinds of address: with one missing, macOS waits five seconds for it at every lookup.
RECORDS = ((1, socket.inet_aton("127.0.0.1")), (28, b"\0" * 15 + b"\1"))


def chosen(port):
    """The name this board should have, or None."""
    if sys.platform != "darwin":
        return None
    name = os.environ.get("TICKETS_BOARD_NAME")
    if name is None:
        name = DEFAULT if port == 4777 else ""
    name = name.strip().lower()
    return name if VALID.match(name) else None


def hosts(name, port):
    """What a browser sends as Host for the name, with port 80 and with the board's own port."""
    return (name, "%s:%d" % (name, port)) if name else ()


def publish(name, ready):
    """Give the name to macOS and keep it until the connection ends. Calls ready() once it is registered."""
    library = ctypes.CDLL(None)
    ref = ctypes.c_void_p
    answer = ctypes.CFUNCTYPE(None, ref, ref, ctypes.c_uint32, ctypes.c_int32, ref)
    library.DNSServiceCreateConnection.argtypes = [ctypes.POINTER(ref)]
    library.DNSServiceRegisterRecord.argtypes = [
        ref, ctypes.POINTER(ref), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint16, ctypes.c_uint16,
        ctypes.c_uint16, ctypes.c_char_p, ctypes.c_uint32, answer, ref]
    for call in (library.DNSServiceRefSockFD, library.DNSServiceProcessResult, library.DNSServiceRefDeallocate):
        call.argtypes = [ref]
    connection = ref()
    if library.DNSServiceCreateConnection(ctypes.byref(connection)) != 0:
        raise OSError("macOS's name service did not answer")
    try:
        results = []
        heard = answer(lambda _connection, _record, _flags, error, _context: results.append(error))
        for kind, data in RECORDS:
            if library.DNSServiceRegisterRecord(connection, ctypes.byref(ref()), UNIQUE, LOCAL_ONLY, (name + ".").encode(),
                                                kind, 1, len(data), data, 120, heard, None) != 0:
                raise OSError("macOS did not take the name")
        told = False
        while True:
            select.select([library.DNSServiceRefSockFD(connection)], [], [])
            if library.DNSServiceProcessResult(connection) != 0:
                raise OSError("macOS's name service went away")
            if any(results):
                raise OSError("the name is taken")
            if len(results) >= len(RECORDS) and not told:
                told = True
                ready()
    finally:
        library.DNSServiceRefDeallocate(connection)


class PortEighty(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        self.socket.setsockopt(socket.IPPROTO_IPV6, IPV6_BOUND_IF, socket.if_nametoindex("lo0"))
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)
        self.server_name, self.server_port = "localhost", self.server_address[1]

    def verify_request(self, request, client_address):
        return client_address[0] == "::1"


def open_port(handler):
    """Serve the board on port 80 too. False when something else has it."""
    try:
        server = PortEighty(("::", 80), handler)
    except OSError:
        return False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return True


def answers(address):
    """True when this very board, not another program, answers on the address."""
    try:
        # No proxy: the name exists on this machine only.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(address + "/api/ping", timeout=3) as response:
            return json.load(response).get("pid") == os.getpid()
    except Exception:
        return False


def working(name, port, ask=answers):
    """The shortest address with the name that reaches this board, or None."""
    for host in hosts(name, port):
        if ask("http://" + host):
            return "http://" + host
    return None


def keep(name, port, handler, tell):
    """Keep the name for as long as the board runs. tell(address) says what it is now, None when it does not work."""
    open_port(handler)
    while True:
        try:
            # Asked from another thread: this one has to keep listening to the name service.
            publish(name, lambda: threading.Thread(target=lambda: tell(working(name, port)), daemon=True).start())
        except Exception:
            tell(None)
        time.sleep(30)
