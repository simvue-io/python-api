"""Simvue Alert Retrieval.

To simplify case whereby user does not know the alert type associated
with an identifier, use a generic alert object.
"""

import http
import json
import typing

import pydantic

from simvue.api.url import URL
from simvue.config.user import SimvueConfiguration

try:
    from typing import override
except ImportError:
    from typing_extensions import override

from collections.abc import Generator

from simvue.api.objects.alert.user import UserAlert
from simvue.api.objects.base import Sort
from simvue.api.request import get as sv_get
from simvue.api.request import get_json_from_response

from .base import AlertBase
from .events import EventsAlert
from .metrics import MetricsRangeAlert, MetricsThresholdAlert

AlertType = EventsAlert | UserAlert | MetricsThresholdAlert | MetricsRangeAlert


class AlertSort(Sort):
    """Sorting object for Alert retrieval."""

    @pydantic.field_validator("column")
    @classmethod
    def check_column(cls, column: str) -> str:
        if column and column not in {"name", "created"}:
            raise ValueError(f"Invalid sort column for alerts '{column}'")
        return column


class Alert:
    """Simvue Alert.

    Generic Simvue alert retrieval class.

    """

    @override
    @pydantic.validate_call()
    def __new__(
        cls,
        identifier: str | None = None,
        *,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs: typing.Any,
    ) -> AlertType:
        """Retrieve an object representing an alert on the server by id.

        Parameters
        ----------
        identifier : str
            identifier of alert to retrieve
        server_url: str | None, optional
            alternative server URL, default None
        server_token : str | None, optional
            token for alternative server, default None
        **kwargs : Any
            additional retrieval arguments

        Returns
        -------
        MetricsThresholdAlert | MetricRangeAlert | UserAlert | EventsAlert
            object representing an alert

        """
        _alert_pre = AlertBase(
            identifier=identifier,
            server_url=server_url,
            server_token=server_token,
            **kwargs,
        )
        if (
            identifier is not None
            and identifier.startswith("offline_")
            and not _alert_pre.staging.get("source", None)
        ):
            raise RuntimeError(
                "Cannot determine Alert type - this is likely because you "
                "are attempting to reconnect to an offline alert which "
                "has already been sent to the server. To fix this, use the "
                "exact Alert type instead "
                "(eg MetricThresholdAlert, MetricRangeAlert etc).",
            )
        if _alert_pre.source == "events":
            return EventsAlert(
                identifier=identifier,
                server_url=server_url,
                server_token=server_token,
                **kwargs,
            )
        if _alert_pre.source == "metrics" and _alert_pre.get_alert().get("threshold"):
            return MetricsThresholdAlert(
                identifier=identifier,
                server_url=server_url,
                server_token=server_token,
                **kwargs,
            )
        if _alert_pre.source == "metrics":
            return MetricsRangeAlert(
                identifier=identifier,
                server_url=server_url,
                server_token=server_token,
                **kwargs,
            )
        if _alert_pre.source == "user":
            return UserAlert(
                identifier=identifier,
                server_url=server_url,
                server_token=server_token,
                **kwargs,
            )

        _out_msg: str = f"Unknown source type '{_alert_pre.source}'"
        raise RuntimeError(_out_msg)

    @classmethod
    @pydantic.validate_call
    def get(
        cls,
        *,
        count: int | None = None,
        offset: int | None = None,
        sorting: list[AlertSort] | None = None,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs: typing.Any,
    ) -> Generator[tuple[str, AlertType]]:
        """Fetch all alerts from the server for the current user.

        Parameters
        ----------
        count : int, optional
            limit the number of results, default of None returns all.
        offset : int, optional
            start index for returned results, default of None starts at 0.
        sorting : list[dict] | None, optional
            list of sorting definitions in the form {'column': str, 'descending': bool}
        server_url: str | None, optional
            alternative server URL, default None
        server_token : str | None, optional
            token for alternative server, default None
        **kwargs : Any
            additional retrieval arguments

        Yields
        ------
        tuple[str, AlertType]
            identifier for an alert
            the alert itself as a class instance

        """
        # Currently no alert filters
        _ = kwargs.pop("filters", None)

        _config: SimvueConfiguration = SimvueConfiguration.fetch(
            mode="online",
            server_url=server_url,
            server_token=server_token,
        )

        _url = URL(f"{_config.server.url}") / AlertBase.endpoint()
        _params: dict[str, int | str] = {"start": offset, "count": count}

        if sorting:
            _params["sorting"] = json.dumps([sort.to_params() for sort in sorting])

        _response = sv_get(
            f"{_url}",
            headers=_config.headers,
            params=_params | kwargs,
            verify=_config.server_verify,
        )

        _label: str = cls.__name__.lower()
        _json_response = get_json_from_response(
            response=_response,
            expected_status=[http.HTTPStatus.OK],
            scenario=f"Retrieval of {_label}s",
        )
        _json_response = typing.cast(
            "dict[str, list[dict[str, object]]]", _json_response
        )

        if (_data := _json_response.get("data")) is None:
            _out_msg: str = f"Expected key 'data' for retrieval of {_label}s"
            raise RuntimeError(_out_msg)

        for _entry in _data:
            _id = _entry.pop("id")
            if _entry["source"] == "events":
                yield (
                    _id,
                    EventsAlert(
                        _read_only=True,
                        identifier=_id,
                        server_url=server_url,
                        server_token=server_token,
                        _local=True,
                        _offline=False,
                        _user_agent=None,
                        **_entry,
                    ),
                )
            elif _entry["source"] == "user":
                yield (
                    _id,
                    UserAlert(
                        _read_only=True,
                        identifier=_id,
                        server_url=server_url,
                        server_token=server_token,
                        _local=True,
                        **_entry,
                    ),
                )
            elif (
                _entry["source"] == "metrics"
                and typing.cast("dict[str, float]", _entry.get("alert", {})).get(
                    "threshold"
                )
                is not None
            ):
                yield (
                    _id,
                    MetricsThresholdAlert(
                        _local=True,
                        _read_only=True,
                        identifier=_id,
                        server_url=server_url,
                        server_token=server_token,
                        **_entry,
                    ),
                )
            elif (
                _entry["source"] == "metrics"
                and _entry.get("alert", {}).get("threshold") is not None  # pyright: ignore[reportAttributeAccessIssue]
            ):
                yield (
                    _id,
                    MetricsThresholdAlert(
                        _local=True,
                        _read_only=True,
                        identifier=_id,
                        server_url=server_url,
                        server_token=server_token,
                        _offline=False,
                        _user_agent=None,
                        **_entry,
                    ),
                )
            elif (
                _entry["source"] == "metrics"
                and _entry.get("alert", {}).get("range_low") is not None  # pyright: ignore[reportAttributeAccessIssue]
            ):
                yield (
                    _id,
                    MetricsRangeAlert(
                        _local=True,
                        _read_only=True,
                        identifier=_id,
                        server_url=server_url,
                        server_token=server_token,
                        **_entry,
                    ),
                )
            else:
                _out_msg = (
                    f"Unrecognised alert source '{_entry['source']}' "
                    + f"with data '{_entry}'",
                )
                raise RuntimeError(_out_msg)
