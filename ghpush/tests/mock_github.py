"""Minimal in-memory GitHub REST mock for ghpush tests (Git Data + contents + pages)."""
import base64, hashlib, json, os, sys, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {}


def reset(pages=None, files=None, cname_file=None, push=True, default_branch="main"):
    blobs, trees, commits = {}, {}, {}
    files = dict(files or {})
    if cname_file:
        files[cname_file[0]] = cname_file[1].encode()
    tree = {}
    for p, data in files.items():
        sha = hashlib.sha1(data).hexdigest(); blobs[sha] = data; tree[p] = sha
    tsha = _tree_sha(tree); trees[tsha] = tree
    csha = hashlib.sha1(b"init" + tsha.encode()).hexdigest()
    commits[csha] = {"tree": tsha, "parents": [], "message": "init"}
    STATE.clear()
    STATE.update(blobs=blobs, trees=trees, commits=commits, refs={default_branch: csha}, pages=pages,
                 push=push, default_branch=default_branch, log=[], race=False)


def _tree_sha(tree):
    return hashlib.sha1(json.dumps(sorted(tree.items())).encode()).hexdigest()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else {}

    def handle_any(self, method):
        if self.headers.get("Authorization") != "Bearer test-token":
            return self._send(401, {"message": "Bad credentials"})
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        path = urllib.parse.unquote(u.path)
        STATE["log"].append((method, path))
        S = STATE
        if path == "/user":
            return self._send(200, {"login": "musma21"})
        pre = "/repos/musma21/public-download"
        if not path.lower().startswith(pre.lower()):
            return self._send(404, {"message": "Not Found"})
        rest = path[len(pre):]
        if rest == "" and method == "GET":
            return self._send(200, {"name": "public-download", "owner": {"login": "musma21"},
                                    "default_branch": S["default_branch"], "archived": False,
                                    "permissions": {"push": S["push"]}})
        if rest.startswith("/git/ref/heads/") and method == "GET":
            b = rest[len("/git/ref/heads/"):]
            if b not in S["refs"]: return self._send(404, {"message": "Not Found"})
            return self._send(200, {"object": {"sha": S["refs"][b]}})
        if rest.startswith("/git/commits/") and method == "GET":
            c = S["commits"][rest.split("/")[-1]]
            return self._send(200, {"tree": {"sha": c["tree"]}})
        if rest == "/git/blobs" and method == "POST":
            d = self._body(); data = base64.b64decode(d["content"])
            sha = hashlib.sha1(data).hexdigest(); S["blobs"][sha] = data
            return self._send(201, {"sha": sha})
        if rest == "/git/trees" and method == "POST":
            d = self._body(); t = dict(S["trees"][d["base_tree"]])
            for e in d["tree"]: t[e["path"]] = e["sha"]
            sha = _tree_sha(t); S["trees"][sha] = t
            return self._send(201, {"sha": sha})
        if rest == "/git/commits" and method == "POST":
            d = self._body(); sha = hashlib.sha1(json.dumps(d).encode()).hexdigest()
            S["commits"][sha] = {"tree": d["tree"], "parents": d["parents"], "message": d["message"]}
            return self._send(201, {"sha": sha})
        if rest.startswith("/git/refs/heads/") and method == "PATCH":
            b = rest[len("/git/refs/heads/"):]; d = self._body()
            if S["race"] or S["commits"][d["sha"]]["parents"][0] != S["refs"][b]:
                return self._send(422, {"message": "Update is not a fast forward"})
            S["refs"][b] = d["sha"]; return self._send(200, {"object": {"sha": d["sha"]}})
        if rest == "/git/refs" and method == "POST":
            d = self._body(); S["refs"][d["ref"].split("/")[-1]] = d["sha"]
            return self._send(201, {"ref": d["ref"]})
        if rest == "/pages" and method == "GET":
            if not S["pages"]: return self._send(404, {"message": "Not Found"})
            return self._send(200, S["pages"])
        if rest.startswith("/contents") and method == "GET":
            folder = rest[len("/contents"):].strip("/")
            ref = q.get("ref", [S["default_branch"]])[0]
            csha = S["refs"].get(ref, ref); tree = S["trees"][S["commits"][csha]["tree"]]
            if folder in tree:
                data = S["blobs"][tree[folder]]
                return self._send(200, {"type": "file", "name": folder.split("/")[-1], "size": len(data),
                                        "content": base64.b64encode(data).decode()})
            items, prefix = {}, (folder + "/" if folder else "")
            for p, sha in tree.items():
                if not p.startswith(prefix): continue
                r = p[len(prefix):]; head = r.split("/")[0]
                if "/" in r: items[head] = {"type": "dir", "name": head, "size": 0}
                else: items[head] = {"type": "file", "name": head, "size": len(S["blobs"][sha])}
            if not items: return self._send(404, {"message": "Not Found"})
            return self._send(200, list(items.values()))
        return self._send(404, {"message": "Not Found: %s %s" % (method, rest)})

    def do_GET(self): self.handle_any("GET")
    def do_POST(self): self.handle_any("POST")
    def do_PATCH(self): self.handle_any("PATCH")


def serve():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
