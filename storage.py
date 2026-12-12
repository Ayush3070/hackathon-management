"""
Where submission zips live.

* LocalStorage    files in UPLOAD_DIR (default; exactly the v1.2 behaviour).
* S3Storage       a PRIVATE bucket on any S3-compatible service through boto3: Neon Object
                  Storage (recommended: same Neon project as the database), Cloudflare R2,
                  AWS S3 ... Picked when S3_BUCKET plus an access key and secret are set.
                  Keys/endpoint/region are read from S3_* or, as a fallback, from the
                  standard AWS_* names that Neon's Connect -> Storage tab and `neon env pull`
                  print (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_ENDPOINT_URL_S3, AWS_REGION).
                  Path-style addressing is used (Neon requires it; R2 and AWS accept it).
* SupabaseStorage a PRIVATE Supabase Storage bucket, through its REST API with `requests`.
                  Picked when SUPABASE_URL, SUPABASE_SERVICE_KEY and SUPABASE_BUCKET are all set
                  (and no S3_* bucket is configured).

The keys stay inside the storage object (in app.extensions, never app.config, so
templates can't reach them). Browsers never talk to the bucket with
it: downloads are 302 redirects to short-lived signed URLs, issued only after the same
permission check the local download uses.
"""
import os
import shutil
import tempfile
import threading
from urllib.parse import quote

import requests


class StorageError(RuntimeError):
    pass


class LocalStorage:
    kind = "local"
    remote = False

    def __init__(self, root):
        self.root = root

    def _dir(self):
        os.makedirs(self.root, exist_ok=True)
        return self.root

    def path(self, name):
        return os.path.join(self._dir(), name)

    def save(self, name, data, content_type="application/zip"):
        with open(self.path(name), "wb") as fh:
            fh.write(data)

    def local_path(self, name):
        """A readable local file for zip browsing, or None if missing."""
        p = self.path(name)
        return p if os.path.exists(p) else None

    def delete(self, name):
        p = self.path(name)
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


class SupabaseStorage:
    kind = "supabase"
    remote = True

    def __init__(self, url, service_key, bucket, session=None, cache_dir=None,
                 cache_files=int(os.environ.get("STORAGE_CACHE_FILES", "20")), timeout=120):
        self.base = url.rstrip("/") + "/storage/v1"
        self.bucket = bucket
        self._key = service_key
        self.session = session or requests.Session()
        self.timeout = timeout
        self.cache_dir = cache_dir or os.path.join(tempfile.gettempdir(), "hackfest-storage-cache")
        self.cache_files = cache_files
        self._lock = threading.Lock()

    def __repr__(self):  # never print the key
        return f"SupabaseStorage(base={self.base!r}, bucket={self.bucket!r})"

    def _headers(self, **extra):
        h = {"Authorization": f"Bearer {self._key}", "apikey": self._key}
        h.update(extra)
        return h

    def _obj(self, name):
        return f"{quote(self.bucket)}/{quote(name)}"

    def _check(self, r, what):
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.json().get("error") or r.text
            except ValueError:
                msg = r.text
            raise StorageError(f"Supabase Storage {what} failed ({r.status_code}): {str(msg)[:200]}")
        return r

    # -- API --
    def save(self, name, data, content_type="application/zip"):
        r = self.session.post(f"{self.base}/object/{self._obj(name)}", data=data, timeout=self.timeout,
                              headers=self._headers(**{"Content-Type": content_type, "x-upsert": "false",
                                                       "cache-control": "3600"}))
        self._check(r, "upload")

    def download(self, name):
        r = self.session.get(f"{self.base}/object/authenticated/{self._obj(name)}",
                             headers=self._headers(), timeout=self.timeout)
        if r.status_code in (400, 404):
            return None
        return self._check(r, "download").content

    def local_path(self, name):
        """Download once into a small on-disk cache so judges can browse the zip.
        Stored names are random uuids and never overwritten, so the cache can't go stale."""
        os.makedirs(self.cache_dir, exist_ok=True)
        p = os.path.join(self.cache_dir, name)
        if os.path.exists(p):
            os.utime(p)
            return p
        data = self.download(name)
        if data is None:
            return None
        with self._lock:
            fd, tmp = tempfile.mkstemp(dir=self.cache_dir)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, p)
            self._trim_cache()
        return p

    def _trim_cache(self):
        try:
            files = sorted((os.path.join(self.cache_dir, f) for f in os.listdir(self.cache_dir)),
                           key=os.path.getmtime, reverse=True)
            for f in files[self.cache_files:]:
                os.remove(f)
        except OSError:
            pass

    def signed_url(self, name, expires_in=60, download_name=None):
        r = self.session.post(f"{self.base}/object/sign/{self._obj(name)}", json={"expiresIn": int(expires_in)},
                              headers=self._headers(), timeout=30)
        data = self._check(r, "signing").json()
        path = data.get("signedURL") or data.get("signedUrl")
        if not path:
            raise StorageError("Supabase Storage returned no signed URL")
        url = path if path.startswith("http") else self.base + (path if path.startswith("/") else "/" + path)
        if download_name:
            url += ("&" if "?" in url else "?") + "download=" + quote(download_name)
        return url

    def delete(self, name):
        try:
            r = self.session.delete(f"{self.base}/object/{quote(self.bucket)}", json={"prefixes": [name]},
                                    headers=self._headers(), timeout=30)
            self._check(r, "delete")
        except (requests.RequestException, StorageError):
            pass  # a leftover object is harmless; never fail the user's request over it
        p = os.path.join(self.cache_dir, name)
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass

    def clear_cache(self):
        shutil.rmtree(self.cache_dir, ignore_errors=True)


class S3Storage:
    """Private bucket on any S3-compatible service. Same surface as SupabaseStorage."""
    kind = "s3"
    remote = True

    def __init__(self, bucket, access_key, secret_key, endpoint_url=None, region="auto",
                 client=None, cache_dir=None,
                 cache_files=int(os.environ.get("STORAGE_CACHE_FILES", "20"))):
        self.bucket = bucket
        self.endpoint_url = endpoint_url or None
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.client(
                "s3", endpoint_url=self.endpoint_url, region_name=region or "auto",
                aws_access_key_id=access_key, aws_secret_access_key=secret_key,
                config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                              retries={"max_attempts": 4, "mode": "standard"},  # also backs off on 503 SlowDown
                              request_checksum_calculation="when_required",
                              response_checksum_validation="when_required",
                              connect_timeout=10, read_timeout=120))
        self.client = client
        self.cache_dir = cache_dir or os.path.join(tempfile.gettempdir(), "hackfest-storage-cache")
        self.cache_files = cache_files
        self._lock = threading.Lock()

    def __repr__(self):  # never print the keys
        return f"S3Storage(endpoint={self.endpoint_url!r}, bucket={self.bucket!r})"

    def _wrap(self, what, fn, *a, **kw):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            return fn(*a, **kw)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "?")
            raise StorageError(f"S3 {what} failed ({code}): {str(e)[:200]}") from None
        except BotoCoreError as e:
            raise StorageError(f"S3 {what} failed: {str(e)[:200]}") from None

    def save(self, name, data, content_type="application/zip"):
        self._wrap("upload", self.client.put_object, Bucket=self.bucket, Key=name, Body=data,
                   ContentType=content_type)

    def download(self, name):
        from botocore.exceptions import ClientError
        try:
            return self.client.get_object(Bucket=self.bucket, Key=name)["Body"].read()
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
                return None
            raise StorageError(f"S3 download failed: {str(e)[:200]}") from None

    local_path = SupabaseStorage.local_path
    _trim_cache = SupabaseStorage._trim_cache
    clear_cache = SupabaseStorage.clear_cache

    def signed_url(self, name, expires_in=60, download_name=None):
        params = {"Bucket": self.bucket, "Key": name}
        if download_name:
            params["ResponseContentDisposition"] = f'attachment; filename="{download_name}"'
        return self._wrap("signing", self.client.generate_presigned_url, "get_object",
                          Params=params, ExpiresIn=int(expires_in))

    def delete(self, name):
        try:
            self._wrap("delete", self.client.delete_object, Bucket=self.bucket, Key=name)
        except StorageError:
            pass  # a leftover object is harmless; never fail the user's request over it
        p = os.path.join(self.cache_dir, name)
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


def _env(*names):
    for n in names:
        v = (os.environ.get(n) or "").strip()
        if v:
            return v
    return None


def s3_settings():
    bucket = _env("S3_BUCKET")
    key = _env("S3_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID")
    secret = _env("S3_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY")
    if not (bucket and key and secret):
        return None
    return dict(bucket=bucket, access_key=key, secret_key=secret,
                endpoint_url=_env("S3_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_ENDPOINT_URL"),
                region=_env("S3_REGION", "AWS_REGION") or "auto")


def supabase_settings():
    url = (os.environ.get("SUPABASE_URL") or "").strip()
    key = (os.environ.get("SUPABASE_SERVICE_KEY") or "").strip()
    bucket = (os.environ.get("SUPABASE_BUCKET") or "").strip()
    return (url, key, bucket) if (url and key and bucket) else None


def from_env(upload_dir):
    s3 = s3_settings()
    if s3:
        return S3Storage(**s3)
    s = supabase_settings()
    if s:
        return SupabaseStorage(*s)
    return LocalStorage(upload_dir)


def current():
    from flask import current_app
    return current_app.extensions["storage"]
