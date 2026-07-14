"""Harness API: seeding, whitelist rejection (acceptance #1), history, diff,
activate/rollback pointer moves."""

import uuid
from typing import Any

import httpx
import yaml

from app.modes import mode_template_yaml
from tests.conftest import ClientFactory


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


async def _create_workspace(client: httpx.AsyncClient, mode: str = "docs_qa") -> str:
    response = await client.post("/workspaces", json={"name": "H", "mode": mode})
    assert response.status_code == 201
    assert response.json()["active_harness_version"] == 1
    return str(response.json()["id"])


def _valid_harness(**section_overrides: dict[str, Any]) -> dict[str, Any]:
    base: dict[str, Any] = yaml.safe_load(mode_template_yaml("docs_qa"))
    for section, overrides in section_overrides.items():
        base[section] = {**base[section], **overrides}
    return base


async def test_new_workspace_serves_its_mode_template_as_active_v1(
    make_client: ClientFactory,
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client, mode="codebase_assistant")

    response = await client.get(f"/workspaces/{workspace_id}/harness")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 1
    assert body["active"] is True
    assert body["created_by"] == "user"
    assert body["parent_version"] is None
    assert body["schema_valid"] is True
    assert body["harness"] == yaml.safe_load(mode_template_yaml("codebase_assistant"))


async def test_unknown_key_is_rejected_with_a_precise_error(
    make_client: ClientFactory,
) -> None:
    """Acceptance #1a: the whitelist rejects unknown keys, naming the exact key."""
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    harness = _valid_harness()
    harness["retrieval"]["judge_rubric"] = "evil"
    response = await client.post(
        f"/workspaces/{workspace_id}/harness", json={"harness": harness}
    )
    assert response.status_code == 422
    [error] = [
        e for e in response.json()["detail"] if "judge_rubric" in e["loc"]
    ]
    assert error["loc"] == ["body", "harness", "retrieval", "judge_rubric"]
    assert "Extra inputs are not permitted" in error["msg"]

    # And nothing was appended to the ledger.
    history = await client.get(f"/workspaces/{workspace_id}/harness/versions")
    assert [v["version"] for v in history.json()] == [1]


async def test_overlong_prompt_block_is_rejected_with_a_precise_error(
    make_client: ClientFactory,
) -> None:
    """Acceptance #1b: per-block length caps hold, naming the offending block."""
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    harness = _valid_harness(prompt={"system_blocks": ["ok", "x" * 2001]})
    response = await client.post(
        f"/workspaces/{workspace_id}/harness", json={"harness": harness}
    )
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", "harness", "prompt", "system_blocks", 1]
    assert "at most 2000 characters" in error["msg"]


async def test_create_appends_without_activating(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)

    created = await client.post(
        f"/workspaces/{workspace_id}/harness",
        json={"harness": _valid_harness(retrieval={"top_k": 9}), "comment": "wider net"},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["version"] == 2
    assert body["parent_version"] == 1
    assert body["created_by"] == "user"
    assert body["comment"] == "wider net"
    assert body["active"] is False, "creation must not move the active pointer"
    assert body["harness"]["retrieval"]["top_k"] == 9

    active = await client.get(f"/workspaces/{workspace_id}/harness")
    assert active.json()["version"] == 1


async def test_activate_moves_pointer_and_back(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    await client.post(
        f"/workspaces/{workspace_id}/harness",
        json={"harness": _valid_harness(retrieval={"top_k": 9})},
    )

    activated = await client.post(
        f"/workspaces/{workspace_id}/harness/activate", json={"version": 2}
    )
    assert activated.status_code == 200
    assert activated.json()["version"] == 2 and activated.json()["active"] is True
    assert (await client.get(f"/workspaces/{workspace_id}/harness")).json()["version"] == 2

    # Rollback is the same move, pointed backwards.
    rolled_back = await client.post(
        f"/workspaces/{workspace_id}/harness/activate", json={"version": 1}
    )
    assert rolled_back.status_code == 200
    active = await client.get(f"/workspaces/{workspace_id}/harness")
    assert active.json()["version"] == 1
    assert active.json()["harness"] == yaml.safe_load(mode_template_yaml("docs_qa"))

    workspace = await client.get(f"/workspaces/{workspace_id}")
    assert workspace.json()["active_harness_version"] == 1


async def test_activating_a_missing_version_is_404(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.post(
        f"/workspaces/{workspace_id}/harness/activate", json={"version": 7}
    )
    assert response.status_code == 404
    assert "version 7" in response.json()["detail"]


async def test_history_is_newest_first_and_flags_the_active_row(
    make_client: ClientFactory,
) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    await client.post(
        f"/workspaces/{workspace_id}/harness",
        json={"harness": _valid_harness(retrieval={"top_k": 9})},
    )
    await client.post(
        f"/workspaces/{workspace_id}/harness",
        json={"harness": _valid_harness(chunking={"size": 400})},
    )
    await client.post(f"/workspaces/{workspace_id}/harness/activate", json={"version": 3})

    history = (await client.get(f"/workspaces/{workspace_id}/harness/versions")).json()
    assert [v["version"] for v in history] == [3, 2, 1]
    assert [v["active"] for v in history] == [True, False, False]
    # History rows are summaries; full configs come from /versions/{version}.
    assert "harness" not in history[0]

    v2 = await client.get(f"/workspaces/{workspace_id}/harness/versions/2")
    assert v2.status_code == 200
    assert v2.json()["harness"]["retrieval"]["top_k"] == 9


async def test_diff_is_key_level(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    await client.post(
        f"/workspaces/{workspace_id}/harness",
        json={
            "harness": _valid_harness(
                retrieval={"top_k": 9},
                generation={"temperature": 0.4},
                prompt={"answer_rules": ["Answer only from the retrieved data."]},
            ),
            "comment": "tuning",
        },
    )

    response = await client.get(
        f"/workspaces/{workspace_id}/harness/diff",
        params={"from_version": 1, "to_version": 2},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["from_version"] == 1 and body["to_version"] == 2
    changes = {c["key"]: c for c in body["changes"]}
    assert set(changes) == {
        "retrieval.top_k",
        "generation.temperature",
        "prompt.answer_rules",
    }
    assert changes["retrieval.top_k"] == {
        "key": "retrieval.top_k",
        "op": "changed",
        "from_value": 5,
        "to_value": 9,
    }
    assert changes["prompt.answer_rules"]["op"] == "changed"
    assert changes["prompt.answer_rules"]["from_value"] == [
        "Answer only from the retrieved data.",
        "Quote figures, dates, and names exactly as they appear.",
    ]


async def test_diff_against_a_missing_version_is_404(make_client: ClientFactory) -> None:
    client = make_client(_org())
    workspace_id = await _create_workspace(client)
    response = await client.get(
        f"/workspaces/{workspace_id}/harness/diff",
        params={"from_version": 1, "to_version": 12},
    )
    assert response.status_code == 404
