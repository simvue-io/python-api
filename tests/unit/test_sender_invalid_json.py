import json

import pytest

from simvue.sender import Sender
from simvue.sender.actions import MetricsUploadAction


@pytest.mark.offline
@pytest.mark.parametrize("threading_threshold", [1, 10])
@pytest.mark.parametrize("invalid", ["", '{"run":'])
def test_sender_skips_invalid_json(tmp_path, mocker, caplog, threading_threshold, invalid):
    mocker.patch("simvue.sender.base.SimvueConfiguration.fetch")
    initialise = mocker.patch.object(MetricsUploadAction, "initialise_object")
    cache = tmp_path / "metrics"
    cache.mkdir()
    bad = cache / "partial.json"
    bad.write_text(invalid)
    good = cache / "complete.json"
    good.write_text('{"run": "ready"}')

    sender = Sender(cache_directory=tmp_path, threading_threshold=threading_threshold)
    sender.upload(objects_to_upload=["metrics"])

    assert bad.name in caplog.text
    assert bad.read_text() == invalid
    assert not good.exists()
    assert not sender.locked
    initialise.assert_called_once_with(online_id=None, run="ready")
    initialise.return_value.commit.assert_called_once()

    # The writer may finish the file between upload attempts.
    bad.write_text('{"run": "later"}')
    sender.upload(objects_to_upload=["metrics"])
    initialise.assert_called_with(online_id=None, run="later")
    assert not bad.exists()


@pytest.mark.offline
def test_sender_raises_on_invalid_json_in_strict_mode(tmp_path, mocker):
    mocker.patch("simvue.sender.base.SimvueConfiguration.fetch")
    cache = tmp_path / "runs"
    cache.mkdir()
    (cache / "empty.json").touch()

    sender = Sender(cache_directory=tmp_path, throw_exceptions=True)
    with pytest.raises(json.JSONDecodeError):
        sender.upload(objects_to_upload=["runs"])
