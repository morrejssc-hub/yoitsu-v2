from trenni.main import _container_reachable_url, _runtime_api_url
from trenni.settings import TrenniSettings


def test_container_reachable_url_rewrites_loopback_hosts() -> None:
    assert (
        _container_reachable_url("http://127.0.0.1:18080")
        == "http://host.containers.internal:18080"
    )
    assert (
        _container_reachable_url("http://localhost:8080/events?limit=1")
        == "http://host.containers.internal:8080/events?limit=1"
    )


def test_container_reachable_url_keeps_external_hosts() -> None:
    assert _container_reachable_url("http://pasloe:8080") == "http://pasloe:8080"


def test_runtime_api_url_uses_host_alias_for_bound_host() -> None:
    settings = TrenniSettings(
        pasloe_url="http://127.0.0.1:8080",
        api_host="0.0.0.0",
        api_port=19091,
    )

    assert _runtime_api_url(settings) == "http://host.containers.internal:19091"
