"""Resolve local and R2 inputs and load bounded metadata without writing files."""

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from io import StringIO
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.parse import unquote, urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


_HEALTH_TTL = 15
_METADATA_LIMIT = 1024 * 1024


@dataclass(frozen=True)
class R2Object:
    bucket: str
    key: str

    def __str__(self):
        return f"s3://{self.bucket}/{self.key}"


InputPath = Path | R2Object


def input_path(value: str | Path) -> InputPath:
    value = os.fspath(value)
    if not value.startswith("s3://"):
        if "://" in value:
            raise ValueError("expected a local path or an s3://bucket/key URI")
        return Path(value).absolute()
    uri = urlsplit(value)
    key = unquote(uri.path[1:], errors="strict")
    if (not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", uri.netloc)
            or "?" in value or "#" in value
            or any(part in {"", ".", ".."} for part in key.split("/"))
            or any(ord(char) < 32 or char == "\x7f" for char in value + key)):
        raise ValueError("expected an s3://bucket/key URI without credentials, query or fragment")
    return R2Object(uri.netloc, key)


def r2_endpoint():
    uri = urlsplit(settings.R2_ENDPOINT_URL or "")
    # Plain HTTP is allowed only for a loopback S3 test server.
    secure = uri.scheme == "https" or (uri.scheme == "http" and uri.hostname in {"127.0.0.1", "::1"})
    if not secure or not uri.hostname or "@" in uri.netloc or uri.path not in {"", "/"} or uri.query or uri.fragment:
        raise ImproperlyConfigured("Set R2_ENDPOINT_URL to the R2 S3 HTTPS endpoint without a bucket or key.")
    return uri


@lru_cache(maxsize=1)
def _r2_client(endpoint_url, pid):  # Keep SDK connections process-local if the web server forks.
    access_key, secret_key = os.environ.get("AWS_ACCESS_KEY_ID"), os.environ.get("AWS_SECRET_ACCESS_KEY")
    if not access_key or not secret_key:
        raise ImproperlyConfigured("Set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY to read-only R2 S3 credentials.")
    return boto3.session.Session().client(
        "s3", endpoint_url=endpoint_url, region_name="auto",
        aws_access_key_id=access_key, aws_secret_access_key=secret_key,
        aws_session_token=os.environ.get("AWS_SESSION_TOKEN"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, connect_timeout=2, read_timeout=5,
                      retries={"mode": "standard", "total_max_attempts": 1}, response_checksum_validation="when_required"),
    )


def _object_client():
    uri = r2_endpoint()
    return _r2_client(f"{uri.scheme}://{uri.netloc}", os.getpid())


@dataclass(frozen=True)
class ObjectIdentity:
    size: int
    etag: str


def _identity(source, metadata):
    size, etag = metadata.get("ContentLength"), metadata.get("ETag")
    if type(size) is not int or size <= 0 or not isinstance(etag, str) or not etag:
        raise OSError(f"Missing size or ETag for R2 object {source}")
    if metadata.get("ContentEncoding", "identity") != "identity":
        raise OSError(f"Upload R2 object {source} without a Content-Encoding header")
    return ObjectIdentity(size, etag)


def _reason(exc):
    return exc.response.get("Error", {}).get("Code", "S3 error") if isinstance(exc, ClientError) else type(exc).__name__


def head_object(source: R2Object) -> ObjectIdentity:
    try:
        metadata = _object_client().head_object(Bucket=source.bucket, Key=source.key)
    except (BotoCoreError, ClientError) as exc:
        raise OSError(f"Cannot inspect R2 object {source}: {_reason(exc)}") from exc
    return _identity(source, metadata)


def _read_metadata(source: R2Object) -> tuple[str, ObjectIdentity]:
    try:
        response = _object_client().get_object(Bucket=source.bucket, Key=source.key)
        with closing(response["Body"]) as body:
            identity = _identity(source, response)
            # GetObject returns a stream. Close oversized objects before reading their bodies.
            if identity.size > _METADATA_LIMIT:
                raise OSError(f"R2 metadata object {source} exceeds the 1 MiB limit")
            data = body.read(identity.size + 1)
    except (BotoCoreError, ClientError) as exc:
        raise OSError(f"Cannot read R2 object {source}: {_reason(exc)}") from exc
    if len(data) != identity.size:
        raise OSError(f"R2 object {source} did not return its declared size")
    try:
        return data.decode("utf-8"), identity
    except UnicodeDecodeError as exc:
        raise ValueError(f"R2 metadata object {source} must be UTF-8") from exc


@contextmanager
def open_text(source: InputPath, *, identities: dict[R2Object, ObjectIdentity] | None = None):
    if isinstance(source, Path):
        with source.open(encoding="utf-8", newline="") as file:
            yield file
        return
    text, identity = _read_metadata(source)
    if identities is not None and identities.setdefault(source, identity) != identity:
        raise OSError(f"R2 object {source} changed during startup")
    with StringIO(text, newline="") as file:
        yield file


@dataclass
class RemoteObjectChecks:
    identities: dict[R2Object, ObjectIdentity]
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _valid_until: float = field(default=0, init=False)
    _unchanged: bool = field(default=False, init=False)

    def unchanged(self, *, cached=False):
        if not self.identities:
            return True
        with self._lock:
            if not cached or monotonic() >= self._valid_until:
                try:
                    self._unchanged = all(head_object(source) == old for source, old in self.identities.items())
                except OSError:
                    self._unchanged = False
                    if not cached:
                        raise
                self._valid_until = monotonic() + _HEALTH_TTL
            return self._unchanged
