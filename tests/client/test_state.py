from Client import __version__
from Client.state import ClientState


def test_client_version():

    assert __version__ == "0.0.5"


def test_client_states():

    expected = {
        "DISCONNECTED",
        "AUTHENTICATING",
        "CONNECTING",
        "SYNCHRONIZING",
        "ONLINE",
        "RECONNECTING",
        "RESYNC_REQUIRED",
        "AUTH_REQUIRED",
        "STOPPED"
    }

    assert {
        state.value
        for state in ClientState
    } == expected

    assert len(ClientState) == 9


def test_state_string_representation():

    assert str(ClientState.ONLINE) == "ONLINE"

    assert ClientState.ONLINE == "ONLINE"


def test_state_from_string():

    assert ClientState("DISCONNECTED") is \
        ClientState.DISCONNECTED
