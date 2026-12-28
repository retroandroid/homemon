"""Bounded local acceptance checks for the reduced test policy."""

import http.client
import ssl
import sys
import time

context = ssl.create_default_context(cafile="ca.pem")


def connect():
    client = http.client.HTTPSConnection(
        "localhost", int(sys.argv[1]), context=context, timeout=3
    )
    client.connect()
    return client


def request(client, path="/health/ready"):
    client.request("GET", path)
    response = client.getresponse()
    response.read()
    return response.status


def expect_closed():
    try:
        client = connect()
    except (ConnectionResetError, ssl.SSLEOFError):
        return
    client.close()
    raise AssertionError("Connection above test allowance reached TLS")


first = connect()
second = connect()
assert request(first) == 200
assert request(second, "/v1/devices") == 401
expect_closed()
assert request(first) == 200
first.close()
second.close()
time.sleep(0.3)
for _ in range(3):
    client = connect()
    assert request(client) == 200
    client.close()
    time.sleep(0.1)
expect_closed()
print("Concurrent and new connection caps enforced, existing session healthy")
time.sleep(21)
client = connect()
assert request(client) == 200
client.close()
print("Access recovered after the rate window expired")
