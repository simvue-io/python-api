"""Simvue Object Artifacts.

Classes for interacting with object based artifacts defined
locally or on a Simvue server

"""

import io
import pathlib
import sys
import typing

import pydantic

from simvue.models import NAME_REGEX
from simvue.serialization import serialize_object
from simvue.utilities import calculate_object_sha256

from .base import ArtifactBase

try:
    from typing import Self, override
except ImportError:
    from typing_extensions import Self, override


class ObjectArtifact(ArtifactBase):
    """Simvue Object Artifact.

    This class is used to connect to/create file object artifact
    objects on the Simvue server, any modification of instance
    attributes is mirrored on the remote object.

    """

    @override
    def __init__(
        self,
        identifier: str | None = None,
        *,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs,
    ) -> None:
        """Initialise a Object Artifact.

        If an identifier is provided a connection will be made to the
        object matching the identifier on the target server.
        Else a new ObjectArtifact instance will be created using
        arguments provided in kwargs.

        Parameters
        ----------
        identifier : str, optional
            the remote server unique id for the target folder
        server_url: str | None, optional
            alternative server URL, default None
        server_token : str | None, optional
            token for alternative server, default None
        **kwargs : dict
            any additional arguments to be passed to the object initialiser

        """
        kwargs.pop("original_path", None)
        super().__init__(
            identifier,
            original_path="",
            server_url=server_url,
            server_token=server_token,
            **kwargs,
        )

    @override
    @classmethod
    @pydantic.validate_call
    @override
    def new(
        cls,
        *,
        name: typing.Annotated[str, pydantic.Field(pattern=NAME_REGEX)],
        storage: str | None,
        obj: object,
        metadata: dict[str, object] | None,
        upload_timeout: int | None = None,
        allow_pickling: bool = True,
        offline: bool = False,
        server_url: str | None = None,
        server_token: pydantic.SecretStr | None = None,
        **kwargs: typing.Any,
    ) -> Self:
        """Create a new artifact either locally or on the server.

        Note all arguments are keyword arguments

        Parameters
        ----------
        name : str
            the name for this artifact
        storage : str | None
            the identifier for the storage location for this object
        obj : Any
            object to serialize and upload
        metadata : dict[str, Any] | None
            supply metadata information for this artifact
        upload_timeout : int | None, optional
            specify the timeout in seconds for upload
        allow_pickling : bool, optional
            whether to allow the object to be pickled if no other
            serialization found. Default is True
        offline : bool, optional
            whether to define this artifact locally, default is False
        server_url: str | None, optional
            alternative server URL, default None
        server_token : str | None, optional
            token for alternative server, default None
        **kwargs : Any
            additional arguments for initialisation

        Returns
        -------
        ObjectArtifact
            an object representing the artifact

        """
        # If the object has been saved as a bytes file, obj will be None
        if obj is None:
            try:
                _data_type = kwargs.pop("mime_type")
                _serialized = kwargs.pop("serialized")
                _checksum = kwargs.pop("checksum")
                _ = kwargs.pop("size")
                _ = kwargs.pop("original_path")
            except KeyError:
                raise ValueError(
                    "Must provide an object to be saved, not None.",
                ) from None

        else:
            _serialization = serialize_object(obj, allow_pickle=allow_pickling)

            if not _serialization or not (_serialized := _serialization[0]):
                _out_msg: str = f"Could not serialize object of type '{type(obj)}'"
                raise ValueError(_out_msg)

            if not (_data_type := _serialization[1]) and not allow_pickling:
                _out_msg = (
                    f"Could not serialize object of type '{type(obj)}' "
                    + "without pickling",
                )
                raise ValueError(_out_msg)

            _checksum = calculate_object_sha256(_serialized)

        _artifact = cls(
            name=name,
            storage=storage,
            size=sys.getsizeof(_serialized),
            mime_type=_data_type,
            checksum=_checksum,
            server_url=server_url,
            server_token=server_token,
            metadata=metadata,
            _offline=offline,
            _read_only=False,
            **kwargs,
        )

        if offline:
            _artifact._init_data = {}
            _artifact._staging["obj"] = None
            _artifact._local_staging_file.parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(
                _artifact._local_staging_file.parent.joinpath(f"{_artifact.id}.object"),
            ).write_bytes(_serialized)

        else:
            _single_post_data = typing.cast(
                "dict[str, dict[str, object]]",
                _artifact._post_single(**_artifact._staging),
            )
            _artifact._init_data = _single_post_data
            _artifact._staging["url"] = _artifact._init_data["url"]

        _artifact._init_data["runs"] = typing.cast(
            "dict[str, object]", kwargs.get("runs") or {}
        )

        if offline:
            return _artifact

        _file_data = io.BytesIO(_serialized)

        _artifact._upload(
            file=_file_data,
            timeout=upload_timeout,
            file_size=len(_file_data.getbuffer()),
        )
        return _artifact
