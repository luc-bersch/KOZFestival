"""C12: de opslag voor foto's en video's van de opbouw (een Railway-bucket,
S3-compatibel).

De bestanden gaan rechtstreeks van de telefoon naar de bucket, met een
ondertekend formulier (presigned POST) dat alleen dit ene bestand, dit type en
deze maximale grootte toelaat. De app-server ziet de grote bestanden dus nooit
en blijft vrij voor de rest. Bekijken gaat via een tijdelijke link.

Instellingen (Railway-variabelen, als verwijzing naar de bucket):
``MEDIA_BUCKET``, ``MEDIA_ENDPOINT``, ``MEDIA_REGION``, ``MEDIA_ACCESS_KEY_ID``
en ``MEDIA_SECRET_ACCESS_KEY``. Zonder die variabelen staat het onderdeel uit.
De sleutel komt nooit in een melding, logregel of auditgebeurtenis.
"""

from functools import lru_cache
from urllib.parse import urlsplit

from django.conf import settings

# Het formulier moet gebruikt zijn binnen een kwartier (het versturen zelf
# mag langer duren); daarna kan er niets meer mee.
UPLOAD_SECONDS = 900
VIEW_SECONDS = 3600


def available():
    return bool(
        settings.MEDIA_BUCKET
        and settings.MEDIA_ENDPOINT
        and settings.MEDIA_ACCESS_KEY_ID
        and settings.MEDIA_SECRET_ACCESS_KEY
    )


def origin():
    """De herkomst van de bucket-URL's (virtual-hosted: de bucket is een
    subdomein van het eindpunt), voor de CSP van de fotopagina's."""
    if not available():
        return ""
    parts = urlsplit(settings.MEDIA_ENDPOINT)
    if settings.MEDIA_PATH_STYLE:
        return f"{parts.scheme}://{parts.netloc}"
    return f"{parts.scheme}://{settings.MEDIA_BUCKET}.{parts.netloc}"


@lru_cache(maxsize=1)
def _client():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.MEDIA_ENDPOINT,
        region_name=settings.MEDIA_REGION or "auto",
        aws_access_key_id=settings.MEDIA_ACCESS_KEY_ID,
        aws_secret_access_key=settings.MEDIA_SECRET_ACCESS_KEY,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if settings.MEDIA_PATH_STYLE else "virtual"},
            connect_timeout=5,
            read_timeout=10,
            retries={"max_attempts": 2},
        ),
    )


def upload_form(key, content_type, max_size):
    """URL en velden voor één upload vanuit de browser."""
    return _client().generate_presigned_post(
        settings.MEDIA_BUCKET,
        key,
        Fields={"Content-Type": content_type},
        Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_size]],
        ExpiresIn=UPLOAD_SECONDS,
    )


def size_of(key):
    """Grootte van een geüpload bestand, of ``None`` als het er niet is."""
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        return _client().head_object(Bucket=settings.MEDIA_BUCKET, Key=key)["ContentLength"]
    except (ClientError, BotoCoreError):
        return None


def view_url(key, *, download_name=""):
    params = {"Bucket": settings.MEDIA_BUCKET, "Key": key}
    if download_name:
        safe = "".join(ch for ch in download_name if ch.isalnum() or ch in "._- ")[:100] or "bestand"
        params["ResponseContentDisposition"] = f'attachment; filename="{safe}"'
    return _client().generate_presigned_url("get_object", Params=params, ExpiresIn=VIEW_SECONDS)


def delete(key):
    _client().delete_object(Bucket=settings.MEDIA_BUCKET, Key=key)


def read_bytes(key):
    """Inhoud van een klein object, of ``None`` als het er niet is."""
    from botocore.exceptions import ClientError

    try:
        return _client().get_object(Bucket=settings.MEDIA_BUCKET, Key=key)["Body"].read()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
            return None
        raise


def write_bytes(key, data, content_type="application/json"):
    _client().put_object(Bucket=settings.MEDIA_BUCKET, Key=key, Body=data, ContentType=content_type)
