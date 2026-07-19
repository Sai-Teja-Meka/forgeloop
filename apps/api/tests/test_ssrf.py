"""SSRF guard on from-URL ingestion. The security-critical unit
(assert_public_url) is tested with an INJECTED resolver, so DNS-rebinding is
simulated hermetically — no real network, no real private services poked.

Marked `tribulation`.
"""

import uuid
from collections.abc import Callable

import pytest

from app import deps
from app.fetchguard import FetchRejectedError, assert_public_url, ip_is_public
from tests.conftest import ClientFactory, RagFakes

pytestmark = pytest.mark.tribulation


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


def _resolves_to(*ips: str) -> Callable[[str], list[str]]:
    return lambda host: list(ips)


# ── the guard core ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",  # loopback
        "10.0.0.5",  # private A
        "192.168.1.1",  # private C
        "169.254.169.254",  # link-local: the cloud metadata endpoint
        "0.0.0.0",  # unspecified
        "224.0.0.1",  # multicast
    ],
)
def test_non_public_addresses_are_denied(ip: str) -> None:
    assert ip_is_public(ip) is False


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "93.184.216.34"])
def test_public_addresses_are_allowed(ip: str) -> None:
    assert ip_is_public(ip) is True


def test_non_http_schemes_are_rejected() -> None:
    for url in ("file:///etc/passwd", "gopher://x/", "ftp://host/f.pdf"):
        with pytest.raises(FetchRejectedError, match="scheme"):
            assert_public_url(url, _resolves_to("8.8.8.8"))


def test_a_public_name_pins_to_its_resolved_ip() -> None:
    host, ip, port = assert_public_url(
        "https://news.example.com/a.pdf", _resolves_to("93.184.216.34")
    )
    assert (host, ip, port) == ("news.example.com", "93.184.216.34", 443)


def test_a_literal_private_ip_host_is_rejected() -> None:
    with pytest.raises(FetchRejectedError, match="non-public"):
        assert_public_url("http://169.254.169.254/latest/meta-data/", _resolves_to())


def test_dns_rebinding_is_rejected_when_any_record_is_private() -> None:
    """A name that resolves to a public AND a private address is refused
    wholesale — the classic rebind hides the private answer among good ones."""
    with pytest.raises(FetchRejectedError, match="non-public"):
        assert_public_url(
            "https://evil.example.com/x.pdf", _resolves_to("93.184.216.34", "10.0.0.1")
        )


def test_a_name_that_does_not_resolve_is_rejected() -> None:
    with pytest.raises(FetchRejectedError, match="did not resolve"):
        assert_public_url("https://nowhere.example.com/x.pdf", _resolves_to())


# ── the endpoint (fetcher overridden; the guard above is the real test) ──────


async def test_from_url_ingests_a_fetched_document(
    rag: RagFakes, make_client: ClientFactory, bypass_app: object
) -> None:
    body = b"The harbor opens at 6am and closes at 10pm."

    async def fake_fetch(url: str) -> bytes:
        return body

    bypass_app.dependency_overrides[deps.get_url_fetcher] = lambda: fake_fetch  # type: ignore[attr-defined]
    client = make_client(_org())
    workspace_id = (
        await client.post("/workspaces", json={"name": "N", "mode": "news_summarizer"})
    ).json()["id"]

    response = await client.post(
        f"/workspaces/{workspace_id}/documents/from-url",
        json={"url": "https://news.example.com/harbor.txt"},
    )
    assert response.status_code == 202
    assert response.json()["filename"] == "harbor.txt"


async def test_from_url_surfaces_a_guard_rejection_as_400(
    rag: RagFakes, make_client: ClientFactory, bypass_app: object
) -> None:
    async def blocked_fetch(url: str) -> bytes:
        raise FetchRejectedError("host resolves to non-public address 10.0.0.1")

    bypass_app.dependency_overrides[deps.get_url_fetcher] = lambda: blocked_fetch  # type: ignore[attr-defined]
    client = make_client(_org())
    workspace_id = (
        await client.post("/workspaces", json={"name": "N", "mode": "news_summarizer"})
    ).json()["id"]

    response = await client.post(
        f"/workspaces/{workspace_id}/documents/from-url",
        json={"url": "https://internal.evil/x.pdf"},
    )
    assert response.status_code == 400
    assert "non-public" in response.json()["detail"]


async def test_from_url_requires_a_known_extension(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    workspace_id = (
        await client.post("/workspaces", json={"name": "N", "mode": "news_summarizer"})
    ).json()["id"]
    response = await client.post(
        f"/workspaces/{workspace_id}/documents/from-url",
        json={"url": "https://news.example.com/article"},
    )
    assert response.status_code == 415
