import httpx

from coordinator.trenni_client import TrenniContainerClient


def _client_with_transport(
    handler: httpx.MockTransport,
    *,
    pod_token: str = "secret-token",
) -> TrenniContainerClient:
    client = TrenniContainerClient("http://trenni:9090", pod_token=pod_token)
    client.close()
    client._client = httpx.Client(
        base_url="http://trenni:9090",
        timeout=30.0,
        headers={"Authorization": f"Bearer {pod_token}"},
        transport=handler,
    )
    return client


def test_get_pod_status_uses_bearer_auth_and_returns_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/pod"
        assert request.headers["Authorization"] == "Bearer secret-token"
        return httpx.Response(200, json={"pod_id": "pod-123", "state": "running"})

    client = _client_with_transport(httpx.MockTransport(handler))
    try:
        assert client.get_pod_status() == {"pod_id": "pod-123", "state": "running"}
    finally:
        client.close()


def test_get_health_reads_health_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, json={"status": "ok"})

    client = _client_with_transport(httpx.MockTransport(handler))
    try:
        assert client.get_health() == {"status": "ok"}
    finally:
        client.close()
