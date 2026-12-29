"""Simvue Server Folder.

Contains a class for remotely connecting to a Simvue folder, or defining
a new folder given relevant arguments.

"""

import datetime
import http
import json
import typing
from collections.abc import Generator

import pydantic

from simvue.api.objects.filter import FoldersFilter
from simvue.api.request import get_json_from_response
from simvue.api.request import put as sv_put
from simvue.exception import ObjectNotFoundError
from simvue.models import DATETIME_FORMAT, FOLDER_REGEX

from .base import SimvueObject, Sort, staging_check, write_only

# Need to use this inside of Generator typing to
# fix bug present in Python 3.10 - see issue #745
try:
    from typing import Self, override
except ImportError:
    from typing_extensions import Self, override


__all__ = ["Folder"]


T = typing.TypeVar("T", bound="Folder")


class FolderSort(Sort):
    @pydantic.field_validator("column")
    @classmethod
    def check_column(cls, column: str) -> str:
        if (
            column
            and column not in {"created", "modified", "path"}
            and not column.startswith("metadata.")
        ):
            _out_msg: str = f"Invalid sort column for folders '{column}"
            raise ValueError(_out_msg)
        return column


class Folder(SimvueObject):
    """Simvue Folder.

    This class is used to connect to/create folder objects on the Simvue server,
    any modification of instance attributes is mirrored on the remote object.

    """

    def __init__(
        self,
        identifier: str | None = None,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs,
    ) -> None:
        """Initialise a Folder.

        If an identifier is provided a connection will be made to the
        object matching the identifier on the target server.
        Else a new Folder will be created using arguments provided in kwargs.

        Parameters
        ----------
        identifier : str | None, optional
            the remote server unique id for the target folder
        server_url: str | None, optional
            alternative server URL, default None
        server_token : str | None, optional
            token for alternative server, default None
        **kwargs : dict
            any additional arguments to be passed to the object initialiser

        """
        super().__init__(
            identifier,
            server_token=server_token,
            server_url=server_url,
            **kwargs,
        )
        self._properties.remove("tree")

    @classmethod
    @pydantic.validate_call
    @override
    def new(
        cls,
        *,
        path: typing.Annotated[str, pydantic.Field(pattern=FOLDER_REGEX)],
        offline: bool = False,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs,
    ) -> Self:
        """Create a new Folder on the Simvue server with the given path."""
        return cls(
            path=path,
            _offline=offline,
            server_url=server_url,
            server_token=server_token,
            _read_only=False,
            **kwargs,
        )

    @classmethod
    @pydantic.validate_call
    @override
    def get(
        cls,
        *,
        count: pydantic.PositiveInt | None = None,
        offset: pydantic.NonNegativeInt | None = None,
        sorting: list[FolderSort] | None = None,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs: typing.Any,
    ) -> Generator[tuple[str, T | None]]:
        """Get folders from the server.

        Parameters
        ----------
        count : int, optional
            limit the number of objects returned, default no limit.
        offset : int, optional
            start index for results, default is 0.
        sorting : list[dict] | None, optional
            list of sorting definitions in the form {'column': str, 'descending': bool}
        server_url: str | None, optional
            alternative server URL, default None
        server_token : str | None, optional
            token for alternative server, default None
        **kwargs : Any
            additional initialisation arguments

        Yields
        ------
        tuple[str, Folder]
            id of run
            Folder object representing object on server

        """
        _params: dict[str, str] = kwargs

        if sorting:
            _params["sorting"] = json.dumps([i.to_params() for i in sorting])

        return super().get(
            server_url=server_url,
            server_token=server_token,
            count=count,
            offset=offset,
            **_params,
        )

    @classmethod
    def filter(cls) -> FoldersFilter:
        _filter_instance: FoldersFilter = FoldersFilter(cls)
        _filter_instance.get.__func__.__doc__ = cls.get.__func__.__doc__
        return _filter_instance

    @override
    def commit(self) -> dict[str, object] | list[dict[str, object]] | None:
        if "starred" in self._staging:
            _star_run: bool = self._staging.pop("starred")
            self._set_favourite(starred=_star_run)
        return super().commit()

    @property
    def tree(self) -> dict[str, object]:
        """Return hierarchy for this folder.

        Returns
        -------
        dict
            a nested dictionary describing the hierarchy

        """
        _level: int = len(self.path.split("/"))
        _folders: Generator[tuple[str, Folder]] = self.__class__.get(
            filters=json.dumps([f"path contains {self.path}"]),
        )
        _paths = [folder.path.split("/") for _, folder in _folders]
        _paths = sorted(_paths, key=len)
        _out_dict: dict[str, object] = {}
        _modifier: dict[str, object] = {}
        for path in _paths:
            if len(path) <= _level:
                continue
            _modifier = _out_dict
            for element in path[1:]:
                _modifier.setdefault(element, {})
                _modifier = _modifier[element]
        return _out_dict

    @property
    @staging_check
    def tags(self) -> list[str]:
        """Return list of tags assigned to this folder."""
        return self._get_attribute("tags")

    @tags.setter
    @write_only
    @pydantic.validate_call
    def tags(self, tags: list[str]) -> None:
        """Set tags assigned to this folder."""
        self._staging["tags"] = tags

    @property
    def path(self) -> str:
        """Return the path of this folder."""
        return self._get_attribute("path")

    @property
    @staging_check
    def description(self) -> str | None:
        """Return the folder description."""
        return self._get().get("description")

    @description.setter
    @write_only
    @pydantic.validate_call
    def description(self, description: str) -> None:
        """Update the folder description."""
        self._staging["description"] = description

    @property
    @staging_check
    def name(self) -> str | None:
        """Return the folder name."""
        return self._get().get("name")

    @name.setter
    @write_only
    @pydantic.validate_call
    def name(self, name: str) -> None:
        """Update the folder name."""
        self._staging["name"] = name

    @property
    @staging_check
    def metadata(
        self,
    ) -> dict[str, int | str | float | dict[str, object] | None] | None:
        """Return the folder metadata."""
        return self._get().get("metadata")

    @metadata.setter
    @write_only
    @pydantic.validate_call
    def metadata(
        self, metadata: dict[str, int | float | str | dict[str, object] | None]
    ) -> None:
        """Update the folder metadata."""
        self._staging["metadata"] = metadata

    @property
    @staging_check
    def star(self) -> bool:
        """Return if this folder is starred."""
        return self._get().get("starred", False)

    @star.setter
    @write_only
    @pydantic.validate_call
    def star(self, is_true: bool = True) -> None:
        """Star this folder as a favourite."""
        self._staging["starred"] = is_true

    @property
    @staging_check
    def ttl(self) -> int:
        """Return the retention period for this folder."""
        return self._get_attribute("ttl")

    @ttl.setter
    @write_only
    @pydantic.validate_call
    def ttl(self, time_seconds: int) -> None:
        """Update the retention period for this folder."""
        self._staging["ttl"] = time_seconds

    @override
    def delete(
        self,
        *,
        recursive: bool | None = False,
        delete_runs: bool | None = False,
        runs_only: bool | None = False,
    ) -> dict[str, typing.Any]:
        """Delete a folder and its contents.

        Parameters
        ----------
        recursive : bool, optional
            whether to delete any sub-folders, default is False.
        delete_runs : bool, optional
            whether to delete any runs in this folder, default is False.
        runs_only : bool, optional
            whether to delete only runs, default is False.

        Returns
        -------
        dict[str, Any]
            information on the deleted content.
        """
        return super().delete(
            recursive=recursive,
            runs=delete_runs,
            runs_only=runs_only,
        )

    @property
    def created(self) -> datetime.datetime | None:
        """Retrieve created datetime for the run."""
        _created: str | None = self._get_attribute("created")
        return (
            datetime.datetime.strptime(_created, DATETIME_FORMAT).replace(
                tzinfo=datetime.timezone.utc,
            )
            if _created
            else None
        )

    def _set_favourite(self, *, starred: bool) -> dict[str, object]:
        """Set starred status."""
        _url = self.url / "starred"
        _response = sv_put(
            f"{_url}",
            headers=self._user_config.headers,
            data={"starred": starred},
            verify=self._user_config.server_verify,
        )
        return get_json_from_response(
            expected_status=[http.HTTPStatus.OK],
            response=_response,
            scenario=f"Applying favourite preference to folder '{self.id}'",
        )


@pydantic.validate_call
def get_folder_from_path(
    path: typing.Annotated[str, pydantic.Field(pattern=FOLDER_REGEX)],
    *,
    server_url: str | None = None,
    server_token: pydantic.SecretStr | None = None,
) -> Folder:
    """Retrieve a folder from its path.

    Parameters
    ----------
    path : str
        folder path on server
    server_url : str | None, optional
        alternative server URL, default None
    server_token : SecretStr | None, optional
        token for alternative server, default None

    Returns
    -------
    Folder
        object representing folder on the server

    Raises
    ------
    ObjectNotFoundError
        if no match was found for this path
    """
    _folders = Folder.get(
        filters=json.dumps([f"path == {path}"]),
        count=1,
        server_url=server_url,
        server_token=server_token,
    )

    if not (_first_entry := next(_folders, None)):
        raise ObjectNotFoundError(obj_type="folder", name=path)

    _, _folder = _first_entry

    if not _folder:
        raise ObjectNotFoundError(obj_type="folder", name=path)

    return _folder
