"""Where Quire listens. The button that saves pages from a browser has the address in it, so it has to stay the same."""
import socket

import pytest

from quire.__main__ import listen


def port_of(sock):
    try:
        return sock.getsockname()[1]
    finally:
        sock.close()


def test_the_usual_port_is_taken_again():
    first = port_of(listen())
    assert 1024 <= first <= 65535 and port_of(listen(usual=first)) == first


def test_another_port_when_the_usual_one_is_taken():
    with listen() as busy:
        busy.listen()
        taken = busy.getsockname()[1]
        assert port_of(listen(usual=taken)) != taken


def test_a_port_that_was_asked_for_is_never_swapped():
    with listen() as busy:
        busy.listen()
        with pytest.raises(OSError):
            listen(busy.getsockname()[1])


def test_only_this_computer_can_reach_it():
    with listen() as sock:
        assert sock.getsockname()[0] == "127.0.0.1" and sock.family == socket.AF_INET
