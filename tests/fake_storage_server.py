"""A tiny HTTP stand-in for Supabase Storage, for the live smoke test.

    python tests/fake_storage_server.py 54321 service-key submissions

Implements the endpoints the app uses (upload, authenticated download, sign, delete)
plus GET on a signed URL, which checks the token and its expiry like the real thing."""
import sys
import time

from flask import Flask, Response, request, jsonify

from fake_storage import FakeSupabaseStorage

port, key, bucket = int(sys.argv[1]), sys.argv[2], sys.argv[3]
fake = FakeSupabaseStorage(f"http://127.0.0.1:{port}", key, bucket)
tokens = {}  # token -> (name, expires_at)
app = Flask(__name__)


@app.route("/storage/v1/object/sign/<bkt>/<path:name>", methods=["GET"])
def signed_get(bkt, name):
    tok = request.args.get("token", "")
    rec = tokens.get(tok)
    if not rec or rec[0] != name or rec[1] < time.time():
        return jsonify({"message": "invalid or expired signature"}), 400
    resp = Response(fake.objects[name], mimetype="application/zip")
    if request.args.get("download"):
        resp.headers["Content-Disposition"] = f'attachment; filename="{request.args["download"]}"'
    return resp


@app.route("/storage/v1/<path:rest>", methods=["GET", "POST", "DELETE"])
def api(rest):
    url = f"http://127.0.0.1:{port}/storage/v1/{rest}"
    body = request.get_json(silent=True) if request.is_json else None
    r = fake.request(request.method, url, headers=dict(request.headers), data=request.get_data(), json=body)
    if request.method == "POST" and rest.startswith("object/sign/") and r.status_code == 200:
        signed = r.json()["signedURL"]
        tok = signed.split("token=")[1]
        tokens[tok] = (rest.split("/", 3)[3], time.time() + body["expiresIn"])
    return Response(r.content, status=r.status_code, mimetype="application/json" if r.status_code != 200
                    or not rest.startswith("object/authenticated") else "application/octet-stream")


@app.route("/_debug/objects")
def objects():
    return jsonify({k: len(v) for k, v in fake.objects.items()})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=port)
