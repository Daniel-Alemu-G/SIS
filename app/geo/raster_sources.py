"""Configure GDAL to open local rasters or read private R2 byte ranges."""

from pathlib import Path

from .storage import InputPath, R2Object, r2_endpoint


RasterPath = Path | str  # A local Path or a GDAL /vsis3/ string.
_VSI_S3 = "/vsis3/"


def raster_path(source: InputPath) -> RasterPath:
    if isinstance(source, R2Object):
        return f"{_VSI_S3}{source.bucket}/{source.key}"
    return source


def raster_options(path: RasterPath) -> dict[str, str]:
    options = {"GDAL_PAM_ENABLED": "NO"}
    if isinstance(path, str) and path.startswith(_VSI_S3):
        endpoint = r2_endpoint()
        options.update(
            AWS_S3_ENDPOINT=endpoint.netloc,  # GDAL < 3.11 expects the host without a URL scheme.
            AWS_HTTPS="YES" if endpoint.scheme == "https" else "NO",
            AWS_DEFAULT_REGION="auto", AWS_VIRTUAL_HOSTING="FALSE", AWS_NO_SIGN_REQUEST="NO",
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_USE_HEAD="YES",
            CPL_VSIL_CURL_ALLOWED_FILENAME=path,  # Do not probe for external overviews or metadata sidecars.
            GDAL_HTTP_CONNECTTIMEOUT="2", GDAL_HTTP_TIMEOUT="5", GDAL_HTTP_MAX_RETRY="1", GDAL_HTTP_RETRY_DELAY="0.5",
        )
    return options
