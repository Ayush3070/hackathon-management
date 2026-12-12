"""In-memory stand-in for the Supabase Storage REST API (no network).

Plugs into storage.SupabaseStorage as its `session`, records every call, and checks
that each one carries the service key, like the real API would."""
import json
from urllib.parse import unquote, urlparse, parse_qs


class FakeResponse:
    def __init__(self, status_code, body=b"", headers=None):
        self.status_code = status_code
        self.content = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = headers or {}

    @property
    def text(self):
        return self.content.decode(errors="replace")

    def json(self):
        return json.loads(self.content or b"null")


class FakeSupabaseStorage:
    def __init__(self, base_url, key, bucket):
        self.base = base_url.rstrip("/") + "/storage/v1"
        self.key = key
        self.bucket = bucket
        self.objects = {}        # name -> bytes
        self.calls = []          # (method, path)
        self.signed = []         # (name, expiresIn)
        self.fail_uploads = False

    def _auth_ok(self, headers):
        h = {k.lower(): v for k, v in headers.items()}
        return h.get("apikey") == self.key and h.get("authorization") == f"Bearer {self.key}"

    def _path(self, url):
        assert url.startswith(self.base), url
        return unquote(urlparse(url).path[len(urlparse(self.base).path):])

    def request(self, method, url, headers=None, data=None, json=None, timeout=None):
        headers = headers or {}
        path = self._path(url)
        self.calls.append((method, path))
        if not self._auth_ok(headers):
            return FakeResponse(401, {"message": "Invalid JWT"})
        parts = path.strip("/").split("/")
        if parts[0] != "object":
            return FakeResponse(404, {"message": "not found"})
        if method == "POST" and parts[1] == "sign":
            bucket, name = parts[2], "/".join(parts[3:])
            if bucket != self.bucket or name not in self.objects:
                return FakeResponse(400, {"message": "Object not found"})
            self.signed.append((name, json["expiresIn"]))
            return FakeResponse(200, {"signedURL": f"/object/sign/{bucket}/{name}?token=tok-{len(self.signed)}"})
        if method == "POST":
            bucket, name = parts[1], "/".join(parts[2:])
            if self.fail_uploads:
                return FakeResponse(500, {"message": "boom"})
            if bucket != self.bucket:
                return FakeResponse(404, {"message": "Bucket not found"})
            if name in self.objects and {k.lower(): v for k, v in headers.items()}.get("x-upsert") != "true":
                return FakeResponse(409, {"message": "The resource already exists", "error": "Duplicate"})
            self.objects[name] = bytes(data)
            return FakeResponse(200, {"Key": f"{bucket}/{name}"})
        if method == "GET" and parts[1] == "authenticated":
            bucket, name = parts[2], "/".join(parts[3:])
            if bucket != self.bucket or name not in self.objects:
                return FakeResponse(400, {"message": "Object not found"})
            return FakeResponse(200, self.objects[name])
        if method == "DELETE":
            bucket = parts[1]
            for name in (json or {}).get("prefixes", []):
                self.objects.pop(name, None)
            return FakeResponse(200, [])
        return FakeResponse(405, {"message": "unsupported"})

    # requests.Session surface used by storage.SupabaseStorage
    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def delete(self, url, **kw):
        return self.request("DELETE", url, **kw)

    def head(self, url, **kw):
        return self.request("HEAD", url, **kw)
