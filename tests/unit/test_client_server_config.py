import json
import time
from pathlib import Path
from typing import Any

import jwt
import pytest
import requests
from pydantic import SecretStr

from simvue.api.objects import Alert, Artifact, FileArtifact, ObjectArtifact
from simvue.client import Client
from simvue.config.user import SimvueConfiguration

pytestmark = [pytest.mark.client, pytest.mark.local]

SERVER_URL = "https://simvue.test/api"
RUN_ID = "test-run-id"
RUN_NAME = "test-run-name"


@pytest.fixture
def server_token() -> SecretStr:
    return SecretStr(
        jwt.encode(
            {"exp": int(time.time()) + 3600},
            "simvue-unit-test-only-signing-key",
            algorithm="HS256",
        ),
    )


@pytest.fixture
def server_responses(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    server_token: SecretStr,
) -> dict[str, Any]:
    for key in (
        "SIMVUE_URL",
        "SIMVUE_TOKEN",
        "SIMVUE_SERVER_PROFILE",
        "SIMVUE_SERVER_CA_CERTIFICATE",
        "SIMVUE_SERVER_CLIENT_CERTIFICATE",
        "SIMVUE_STORAGE_CA_CERTIFICATE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SIMVUE_NO_SERVER_CHECK", "1")
    monkeypatch.setenv("SIMVUE_OFFLINE_DIRECTORY", str(tmp_path / "cache"))
    monkeypatch.setattr(
        SimvueConfiguration,
        "config_file",
        lambda: tmp_path / "missing.toml",
    )
    monkeypatch.setattr(SimvueConfiguration, "_load_pyproject_configs", lambda: None)

    responses: dict[str, Any] = {}

    def get(url: str, *, headers: dict[str, str], **_: Any) -> requests.Response:
        url = str(url)
        assert url.startswith(f"{SERVER_URL}/")
        assert headers["Authorization"] == f"Bearer {server_token.get_secret_value()}"
        response = requests.Response()
        response.url = url
        response.status_code = 200
        response._content = json.dumps(responses[url.removeprefix(SERVER_URL)]).encode()
        return response

    monkeypatch.setattr(requests, "get", get)
    return responses


@pytest.fixture
def client(server_responses: dict[str, Any], server_token: SecretStr) -> Client:
    return Client(server_url=SERVER_URL, server_token=server_token)


@pytest.mark.parametrize("from_run", [False, True], ids=["list", "from-run"])
def test_artifacts_keep_server_config(
    client: Client,
    server_responses: dict[str, Any],
    server_token: SecretStr,
    from_run: bool,
) -> None:
    entries = [
        {"id": "file-id", "name": "output.txt", "original_path": "/tmp/output.txt"},
        {"id": "object-id", "name": "result", "original_path": ""},
    ]
    for entry in entries:
        server_responses[f"/artifacts/{entry['id']}"] = entry

    if from_run:
        server_responses[f"/runs/{RUN_ID}/artifacts"] = entries
        artifacts = dict(
            Artifact.from_run(RUN_ID, server_url=SERVER_URL, server_token=server_token),
        )
    else:
        server_responses["/artifacts"] = {"data": entries}
        artifacts = dict(client.list_artifacts(RUN_ID))

    assert isinstance(artifacts["file-id"], FileArtifact)
    assert isinstance(artifacts["object-id"], ObjectArtifact)
    for entry in entries:
        artifact = artifacts[entry["id"]]
        assert artifact.is_read_only
        artifact.refresh()
        assert artifact.name == entry["name"]


def test_artifact_from_name_keeps_server_config(
    server_responses: dict[str, Any],
    server_token: SecretStr,
) -> None:
    entry = {"id": "object-id", "name": "result", "original_path": ""}
    server_responses[f"/runs/{RUN_ID}/artifacts"] = [entry]
    server_responses["/artifacts/object-id"] = entry

    artifact = Artifact.from_name(
        RUN_ID,
        "result",
        server_url=SERVER_URL,
        server_token=server_token,
    )

    assert isinstance(artifact, ObjectArtifact)
    artifact.refresh()
    assert artifact.name == entry["name"]


@pytest.mark.parametrize("read_only", [True, False])
def test_get_folder_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
    read_only: bool,
) -> None:
    entry = {"id": "folder-id", "path": "/test-folder"}
    server_responses["/folders"] = {"data": [entry]}
    server_responses["/folders/folder-id"] = entry

    folder = client.get_folder(entry["path"], read_only=read_only)

    assert folder is not None
    assert folder.is_read_only is read_only
    folder.refresh()
    assert folder.path == entry["path"]


def test_get_missing_folder_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
) -> None:
    server_responses["/folders"] = {"data": []}

    assert client.get_folder("/missing") is None


def test_get_run_id_from_name_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
) -> None:
    server_responses["/runs"] = {"data": [{"id": RUN_ID, "name": RUN_NAME}]}

    assert client.get_run_id_from_name(RUN_NAME) == RUN_ID


def test_get_metric_names_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
) -> None:
    server_responses[f"/runs/{RUN_ID}"] = {"metrics": {"temperature": {}}}

    assert list(client.get_metrics_names(RUN_ID)) == ["temperature"]


@pytest.mark.parametrize(
    ("run_ids", "run_filters", "use_run_names"),
    [
        (None, None, False),
        (None, [f"name == {RUN_NAME}"], False),
        ([RUN_ID], None, True),
    ],
    ids=["no-filters", "filters", "names"],
)
def test_get_metric_values_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
    run_ids: list[str] | None,
    run_filters: list[str] | None,
    use_run_names: bool,
) -> None:
    server_responses["/runs"] = {"data": [{"id": RUN_ID, "name": RUN_NAME}]}
    server_responses[f"/runs/{RUN_ID}"] = {"name": RUN_NAME}
    server_responses["/metrics"] = {
        RUN_ID: {"temperature": [{"step": 1, "value": 2.5}]},
    }

    values = client.get_metric_values(
        ["temperature"],
        "step",
        run_ids=run_ids,
        run_filters=run_filters,
        use_run_names=use_run_names,
    )

    assert values == {"temperature": {(1, RUN_NAME if use_run_names else RUN_ID): 2.5}}


@pytest.mark.parametrize("names_only", [False, True])
def test_get_alerts_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
    names_only: bool,
) -> None:
    entry = {"id": "alert-id", "source": "user", "name": "test-alert"}
    server_responses["/alerts"] = {"data": [entry]}
    server_responses["/alerts/alert-id"] = entry

    alerts = client.get_alerts(critical_only=False, names_only=names_only)

    assert len(alerts) == 1
    if names_only:
        assert alerts == [entry["name"]]
    else:
        alert = alerts[0]
        alert.refresh()
        assert alert.name == entry["name"]


def test_alert_get_keeps_server_config(
    server_responses: dict[str, Any],
    server_token: SecretStr,
) -> None:
    entries = [
        {"id": "event-alert", "source": "events", "name": "test-event-alert"},
        {"id": "user-alert", "source": "user", "name": "test-user-alert"},
        {
            "id": "threshold-alert",
            "source": "metrics",
            "name": "test-threshold-alert",
            "alert": {"threshold": 0},
        },
        {
            "id": "range-alert",
            "source": "metrics",
            "name": "test-range-alert",
            "alert": {"range_low": 0},
        },
    ]
    server_responses["/alerts"] = {"data": entries}
    for entry in entries:
        server_responses[f"/alerts/{entry['id']}"] = entry

    alerts = dict(Alert.get(server_url=SERVER_URL, server_token=server_token))

    for entry in entries:
        alert = alerts[entry["id"]]
        assert alert.is_read_only
        alert.refresh()
        assert alert.name == entry["name"]


def test_get_run_alerts_uses_client_server(
    client: Client,
    server_responses: dict[str, Any],
) -> None:
    entry = {"id": "alert-id", "source": "events", "name": "test-event-alert"}
    server_responses[f"/runs/{RUN_ID}"] = {"alerts": [{"alert": entry}]}
    server_responses["/alerts/alert-id"] = entry
    server_responses[f"/alerts/alert-id/status/{RUN_ID}"] = {"status": "critical"}

    assert client.get_alerts(run_id=RUN_ID) == [entry["name"]]
