"""ADA-1 offline dependency assurance. No acquisition or production signing commands."""
from __future__ import annotations

import base64
import configparser
import csv
import ctypes
import ctypes.util
import gzip
import hashlib
from importlib.machinery import EXTENSION_SUFFIXES
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
import zipfile


MAX_ARTIFACT = 256 * 1024 * 1024
MAX_EXTRACTED = 512 * 1024 * 1024
MAX_MEMBERS = 100_000
MAX_JSON_DEPTH = 64
HEX = re.compile(r"[0-9a-f]{64}")
COLLECTION = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
CORE_SCRIPTS = {"ansible", "ansible-config", "ansible-console", "ansible-doc",
                "ansible-galaxy", "ansible-inventory", "ansible-playbook", "ansible-pull",
                "ansible-test", "ansible-vault"}
ROOT = Path(__file__).resolve().parents[2]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    """ADA JSON profile: ASCII object keys, UTF-8 strings, bounded integers, no floats."""
    def visit(v):
        if isinstance(v, dict):
            check(all(isinstance(k, str) and k.isascii() for k in v), "non-ASCII key")
            for x in v.values():
                visit(x)
        elif isinstance(v, list):
            for x in v:
                visit(x)
        elif type(v) is int:
            check(abs(v) <= 2**53 - 1, "integer range")
        elif isinstance(v, str):
            v.encode("utf-8", errors="strict")
        else:
            check(v is None or type(v) is bool, "unsupported JSON value")
    visit(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode()


def decode(data):
    check(len(data) <= 8 * 1024 * 1024, "JSON size")
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        depth, quoted, escaped = 0, False, False
        for char in text:
            if quoted:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char in "[{":
                depth += 1
                check(depth <= MAX_JSON_DEPTH, "JSON nesting")
            elif char in "]}":
                depth -= 1
                check(depth >= 0, "invalid JSON")
        def pairs(values):
            result = {}
            for key, value in values:
                check(key not in result, "duplicate JSON key")
                result[key] = value
            return result
        value = json.loads(text, object_pairs_hook=pairs)
        canonical(value)
        return value
    except (RecursionError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid JSON") from exc


def fields(value, required, optional=()):
    check(isinstance(value, dict) and set(required) <= set(value)
          and set(value) <= set(required) | set(optional), "schema fields")


def valid_hash(value):
    return isinstance(value, str) and HEX.fullmatch(value) and value != "0" * 64


def validate_document(name, value):
    from jsonschema import Draft202012Validator
    schema = decode((ROOT / "schemas/ada" / (name + ".schema.json")).read_bytes())
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: str(e.path))
    check(not errors, "schema " + name + (": " + errors[0].message if errors else ""))


def safe_path(name):
    check(isinstance(name, str) and name and "\\" not in name and "\x00" not in name
          and not name.startswith("/") and not re.match(r"^[A-Za-z]:", name), "unsafe path")
    parts = name.split("/")
    check(all(p not in ("", ".", "..") for p in parts), "unsafe path")
    return name


def validate_manifest(manifest):
    from packaging.utils import canonicalize_name
    from packaging.version import Version
    validate_document("manifest", manifest)
    fields(manifest, ("schema_version", "lock", "lock_sha256"))
    check(type(manifest["schema_version"]) is int and manifest["schema_version"] == 1,
          "manifest version")
    lock = manifest["lock"]
    fields(lock, ("schema_version", "resolver", "artifacts"))
    check(type(lock["schema_version"]) is int and lock["schema_version"] == 1
          and isinstance(lock["resolver"], str) and lock["resolver"], "lock version")
    check(valid_hash(manifest["lock_sha256"]) and digest(canonical(lock)) == manifest["lock_sha256"],
          "lock digest")
    check(isinstance(lock["artifacts"], list) and lock["artifacts"], "empty lock")
    ids, files, hashes = set(), set(), set()
    for a in lock["artifacts"]:
        fields(a, ("id", "kind", "name", "version", "file", "size", "sha256", "source",
                   "dependencies", "direct", "license", "authenticity", "platform", "provenance"),
               ("publisher_key", "publisher_signature"))
        check(a["kind"] in ("collection", "wheel"), "artifact kind")
        check(isinstance(a["name"], str) and isinstance(a["version"], str), "identity")
        if a["kind"] == "collection":
            check(COLLECTION.fullmatch(a["name"]), "collection identity")
        else:
            check(a["name"] == canonicalize_name(a["name"]) and
                  re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", a["name"]), "wheel identity")
        Version(a["version"])
        check(a["id"] == a["kind"] + ":" + a["name"], "identity")
        check(a["id"] not in ids and a["file"] not in files and a["sha256"] not in hashes,
              "duplicate artifact")
        ids.add(a["id"])
        files.add(a["file"])
        hashes.add(a["sha256"])
        safe_path(a["file"])
        check("/" not in a["file"] and a["file"].endswith(
            ".tar.gz" if a["kind"] == "collection" else ".whl"), "artifact filename")
        check(type(a["size"]) is int and 0 < a["size"] <= MAX_ARTIFACT
              and valid_hash(a["sha256"]), "artifact size or digest")
        check(type(a["direct"]) is bool and isinstance(a["dependencies"], list)
              and all(isinstance(d, str) for d in a["dependencies"])
              and len(set(a["dependencies"])) == len(a["dependencies"]), "dependency list")
        check(all(isinstance(a[k], str) and a[k] for k in
                  ("source", "license", "platform", "provenance")), "artifact metadata")
        check(a["authenticity"] in ("reviewed-unsigned", "publisher-verified"), "authenticity")
        check(("publisher_key" in a) == ("publisher_signature" in a), "publisher fields")
        check((a["authenticity"] == "publisher-verified") == ("publisher_key" in a),
              "publisher fields")
    check(all(set(a["dependencies"]) <= ids for a in lock["artifacts"]), "missing dependency")
    by_id = {a["id"]: a for a in lock["artifacts"]}
    visited, visiting = set(), set()
    def walk(identity):
        check(identity not in visiting, "dependency cycle")
        if identity in visited:
            return
        visiting.add(identity)
        for dependency in by_id[identity]["dependencies"]:
            walk(dependency)
        visiting.remove(identity)
        visited.add(identity)
    for artifact in lock["artifacts"]:
        if artifact["direct"]:
            walk(artifact["id"])
    check(visited == ids, "unreachable dependency")
    return lock["artifacts"]


def bounded_read(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        check(stat.S_ISREG(st.st_mode) and st.st_size <= limit, "unsafe file or size")
        data = stream.read(limit + 1)
        check(len(data) <= limit, "file size")
        return data


def artifact_bytes(path, item):
    try:
        data = bounded_read(path, item["size"])
    except FileNotFoundError as exc:
        raise ValueError("missing artifact") from exc
    check(len(data) == item["size"], "artifact size")
    check(digest(data) == item["sha256"], "artifact digest")
    return data


def inspect_collection(data, name, version):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
            raw = compressed.read(MAX_EXTRACTED + 1)
        check(len(raw) <= MAX_EXTRACTED, "archive size")
        contents, folded = {}, set()
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            for member in archive:
                path = safe_path(member.name.rstrip("/") if member.isdir() else member.name)
                check(len(folded) < MAX_MEMBERS and path.casefold() not in folded, "archive duplicate or count")
                folded.add(path.casefold())
                check(not member.issym(), "unsafe archive symlink")
                check(not member.islnk(), "unsafe archive hardlink")
                check((member.isfile() or member.isdir()) and not member.issparse()
                      and not member.pax_headers, "unsafe archive member")
                if member.isfile():
                    contents[path] = archive.extractfile(member).read()
        check("MANIFEST.json" in contents and "FILES.json" in contents, "collection metadata")
        manifest = decode(contents["MANIFEST.json"])
        info = manifest["collection_info"]
        check(info["namespace"] + "." + info["name"] == name, "collection identity")
        check(info["version"] == version, "collection version")
        fm = manifest["file_manifest_file"]
        check(fm["name"] == "FILES.json" and fm["chksum_type"] == "sha256"
              and fm["chksum_sha256"] == digest(contents["FILES.json"]), "file manifest digest")
        entries = decode(contents["FILES.json"])["files"]
        seen = set()
        for entry in entries:
            path = entry["name"]
            if path == "." and entry["ftype"] == "dir":
                continue
            safe_path(path)
            check(path not in seen, "duplicate file manifest")
            seen.add(path)
            if entry["ftype"] == "file":
                check(path in contents and entry["chksum_type"] == "sha256"
                      and digest(contents[path]) == entry["chksum_sha256"], "file manifest digest")
            else:
                check(entry["ftype"] == "dir" and path not in contents, "file manifest type")
        check(set(contents) - {"MANIFEST.json", "FILES.json"} <= seen, "unexpected collection file")
        deps = info.get("dependencies", {})
        check(isinstance(deps, dict), "collection dependencies")
        return {"collection:" + k: v for k, v in deps.items()}
    except (KeyError, TypeError, tarfile.TarError, OSError, EOFError) as exc:
        raise ValueError("invalid collection archive") from exc


def verify_installed_collection(data, item, collection_path):
    """Compare installed bytes to the verified archive, including both manifests."""
    inspect_collection(data, item["name"], item["version"])
    ns, name = item["name"].split(".")
    target = collection_path / "ansible_collections" / ns / name
    expected = {}
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data)), mode="r:") as archive:
        for member in archive:
            if member.isfile():
                expected[member.name] = archive.extractfile(member).read()
    check(target.is_dir() and not target.is_symlink(), "installed collection missing")
    actual = {}
    for path in target.rglob("*"):
        check(not path.is_symlink(), "installed collection symlink")
        if path.is_file():
            actual[path.relative_to(target).as_posix()] = bounded_read(path, MAX_EXTRACTED)
        else:
            check(path.is_dir(), "installed collection file type")
    check(actual == expected, "installed collection contents")


def inspect_wheel(data, item):
    from packaging.requirements import Requirement
    from packaging.tags import sys_tags
    from packaging.utils import canonicalize_name, parse_wheel_filename
    from packaging.version import Version
    from email.parser import BytesParser
    try:
        name, version, _, tags = parse_wheel_filename(item["file"])
        check(name == item["name"] and str(version) == item["version"], "wheel identity")
        check(bool(tags & set(sys_tags())) and item["platform"] == "current", "wheel platform")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            check(len(entries) <= MAX_MEMBERS and sum(i.file_size for i in entries) <= MAX_EXTRACTED,
                  "wheel resource bounds")
            seen = set()
            for entry in entries:
                path = safe_path(entry.filename.rstrip("/") if entry.is_dir() else entry.filename)
                check(path.casefold() not in seen, "wheel duplicate")
                seen.add(path.casefold())
                mode = entry.external_attr >> 16
                check(stat.S_IFMT(mode) in (0, stat.S_IFREG, stat.S_IFDIR), "unsafe wheel member")
                parts = path.split("/")
                check(not any(p.endswith(".data") for p in parts)
                      and "__pycache__" not in parts and not path.lower().endswith((".pyc", ".pyo"))
                      and not path.lower().endswith(".pth")
                      and parts[0].lower().split(".")[0] not in ("sitecustomize", "usercustomize"),
                      "unsupported wheel installation hook")
            metadata = [i for i in entries if i.filename.endswith(".dist-info/METADATA")]
            check(len(metadata) == 1 and metadata[0].file_size <= 1024 * 1024, "wheel metadata")
            records = [i for i in entries if i.filename.endswith(".dist-info/RECORD")]
            check(len(records) == 1 and records[0].file_size <= 8 * 1024 * 1024, "wheel record")
            rows = list(csv.reader(io.StringIO(archive.read(records[0]).decode("utf-8"))))
            files = {i.filename for i in entries if not i.is_dir()}
            check(all(len(row) == 3 for row in rows) and len(rows) == len(files)
                  and {row[0] for row in rows} == files, "wheel record inventory")
            for path, encoded, size in rows:
                if path == records[0].filename:
                    check(not encoded and not size, "wheel record self")
                    continue
                content = archive.read(path)
                expected = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
                check(encoded == "sha256=" + expected and size == str(len(content)), "wheel record digest")
            meta = BytesParser().parsebytes(archive.read(metadata[0]))
            check(canonicalize_name(meta["Name"]) == item["name"]
                  and Version(meta["Version"]) == Version(item["version"]), "wheel metadata identity")
            deps = {}
            for text in meta.get_all("Requires-Dist", []):
                req = Requirement(text)
                if req.marker and not req.marker.evaluate({"extra": ""}):
                    continue
                check(not req.url and not req.extras, "unsupported wheel dependency")
                key = "wheel:" + canonicalize_name(req.name)
                check(key not in deps, "duplicate wheel dependency")
                deps[key] = str(req.specifier)
            return deps
    except (zipfile.BadZipFile, KeyError, TypeError) as exc:
        raise ValueError("invalid wheel") from exc


def wheel_files(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {entry.filename: archive.read(entry) for entry in archive.infolist()
                if not entry.is_dir() and not entry.filename.endswith(".dist-info/RECORD")}


def wheel_entrypoints(data, item):
    """Reject script collisions with interpreter/bootstrap and foreign modules."""
    files = wheel_files(data)
    entries = [name for name in files if name.endswith(".dist-info/entry_points.txt")]
    check(len(entries) <= 1, "wheel entry points")
    if not entries:
        return set()
    text = files[entries[0]].decode("utf-8")
    # Limit metadata to the common single-line syntax of ConfigParser and
    # importlib.metadata. In particular, repeated brackets alias executable
    # groups in the installer, and semicolons are not installer comments.
    lines = text.splitlines()
    for line in lines:
        if not line.strip() or line.startswith("#"):
            continue
        if line.startswith("["):
            canonical = re.fullmatch(r"\[[A-Za-z0-9_.-]+\]", line) is not None
            check(canonical, "ambiguous entry point group")
        else:
            check(re.fullmatch(r"[^\s;#\[\]=:][^=:\[\]]*=.+", line), "ambiguous entry point")
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",), comment_prefixes=("#",))
    parser.optionxform = str
    try:
        parser.read_file(lines)
    except configparser.Error as exc:
        raise ValueError("malformed entry points") from exc
    if parser.has_section("gui_scripts"):
        empty_gui = not parser.items("gui_scripts")
        check(empty_gui, "unsupported GUI scripts")
    check(not parser.defaults(), "entry point defaults")
    names = set()
    if parser.has_section("console_scripts"):
        for name, target in parser.items("console_scripts"):
            check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
                  and not name.lower().startswith(("python", "pip", "activate", "easy_install"))
                  and (name.lower() not in CORE_SCRIPTS or item["name"] == "ansible-core"),
                  "unsafe wheel entry point")
            module = target.split(":", 1)[0].strip()
            check(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", module)
                  and (module.replace(".", "/") + ".py" in files
                       or module.replace(".", "/") + "/__init__.py" in files),
                  "foreign wheel entry point")
            names.add(name.casefold())
    return names


def verify_import_ownership(artifacts, blobs):
    from packaging.utils import canonicalize_name
    for item in artifacts:
        if item["kind"] != "wheel":
            continue
        files = wheel_files(blobs[item["id"]])
        for path in files:
            parts = path.split("/")
            top = parts[0].split(".")[0].casefold()
            check(top not in {"pip", "setuptools", "pkg_resources", "_distutils_hack"},
                  "reserved bootstrap namespace")
    verify_module_names(artifacts, blobs)


# mypyc can generate a hash-prefixed top-level module loaded by importlib.
MYPYC_HELPER = re.compile(r"[0-9][0-9a-f]{19}__mypyc")


def verify_module_names(artifacts, blobs):
    modules, paths = {}, []
    suffixes = sorted((".py", *EXTENSION_SUFFIXES), key=len, reverse=True)
    for item in artifacts:
        if item["kind"] != "wheel":
            continue
        files = wheel_files(blobs[item["id"]])
        for path in files:
            parts = path.split("/")
            if parts[0].endswith(".dist-info"):
                continue
            # Auditwheel stores non-importable shared libraries in a
            # distribution-owned top-level <distribution>.libs directory.
            # The wheel payload is still hash-verified on installation.
            if parts[0].endswith(".libs"):
                check(len(parts) == 2 and item.get("name")
                      and canonicalize_name(parts[0][:-5]) == canonicalize_name(item["name"])
                      and re.fullmatch(r"lib[A-Za-z0-9_+.\-]+\.so(?:\.[0-9]+)*", parts[1])
                      and files[path].startswith(b"\x7fELF"),
                      "invalid bundled native library")
                continue
            paths.append((parts, item["id"]))
            suffix = next((s for s in suffixes if parts[-1].endswith(s)), None)
            if suffix is None:
                check(not parts[-1].endswith((".so", ".pyd")), "unsupported extension platform")
                continue
            stem = parts[-1][:-len(suffix)]
            if suffix != ".py":
                payload = files[path]
                helper = (len(parts) == 1 and MYPYC_HELPER.fullmatch(stem)
                          and suffix == EXTENSION_SUFFIXES[0]
                          and payload.startswith(b"\x7fELF"))
                check(stem.isidentifier() or helper, "unsupported extension platform")
            package = stem == "__init__"
            name = tuple(parts[:-1] if package else [*parts[:-1], stem])
            # Include Python shadows and packages in the same ownership check.
            helper_name = len(name) == 1 and MYPYC_HELPER.fullmatch(name[0])
            if not helper_name and (not name or not all(p.isidentifier() for p in name)):
                continue
            kind = "python" if suffix == ".py" else "extension"
            previous = modules.get(name)
            if previous:
                check(previous[0] == item["id"], "cross-owner import identity")
                check(previous[1] == package, "module package collision")
                check(kind not in previous[2], "duplicate import identity")
                previous[2].add(kind)
            else:
                modules[name] = (item["id"], package, {kind})
    for parts, owner in paths:
        limit = len(parts) - 1 if parts[-1] == "__init__.py" else len(parts)
        for depth in range(1, limit):
            module = modules.get(tuple(parts[:depth]))
            if module:
                check(module[0] == owner, "foreign import namespace")
                # Same-owner stubs and JSON data do not create importable children.
                sidecar = parts[-1].endswith((".pyi", ".json"))
                check(module[1] or sidecar, "module package collision")


def site_directory(venv):
    return venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"


def site_snapshot(venv):
    site = site_directory(venv)
    result = {}
    for path in site.rglob("*"):
        check(not path.is_symlink(), "installed wheel symlink")
        if path.is_file():
            result[path.relative_to(site).as_posix()] = digest(bounded_read(path, MAX_EXTRACTED))
    return result


def verify_installed_wheels(artifacts, blobs, venv, bootstrap=None):
    """Compare installed wheel payloads before invoking the installed interpreter."""
    site = site_directory(venv)
    seen = set()
    allowed = set()
    for item in artifacts:
        if item["kind"] != "wheel":
            continue
        for name, expected in wheel_files(blobs[item["id"]]).items():
            folded = name.casefold()
            check(folded not in seen, "wheel file collision")
            seen.add(folded)
            allowed.add(name)
            if ".dist-info/" in name:
                directory = name.split("/", 1)[0]
                allowed.update(directory + "/" + extra for extra in
                               ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json"))
            path = site / name
            check(all(not parent.is_symlink() for parent in (path, *path.parents)
                      if parent != venv.parent), "installed wheel symlink")
            check(bounded_read(path, MAX_EXTRACTED) == expected, "installed wheel contents")
    if bootstrap is not None:
        actual = site_snapshot(venv)
        check(all(actual.get(path) == value for path, value in bootstrap.items()),
              "bootstrap environment modified")
        check(set(actual) <= set(bootstrap) | allowed, "unexpected installed file")


def verify_wheel_versions(normalized, artifacts):
    for a in artifacts:
        if a["kind"] == "wheel":
            check(normalized.get(a["name"]) == a["version"], "installed wheel mismatch")


def verify_signature(public_pem, payload, signature):
    try:
        sig = base64.b64decode(signature, validate=True)
        check(len(sig) == 64, "signature length")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "key").write_text(public_pem)
            public = subprocess.run(["/usr/bin/openssl", "pkey", "-pubin", "-in", root / "key",
                                     "-outform", "DER"], capture_output=True, timeout=15, check=False)
            check(public.returncode == 0 and len(public.stdout) == 44
                  and public.stdout.startswith(bytes.fromhex("302a300506032b6570032100")),
                  "Ed25519 public key required")
            (root / "payload").write_bytes(payload)
            (root / "sig").write_bytes(sig)
            proc = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-verify", "-pubin", "-rawin",
                "-inkey", root / "key", "-in", root / "payload", "-sigfile", root / "sig"],
                capture_output=True, timeout=15, check=False)
            check(proc.returncode == 0, "signature verification")
    except (OSError, subprocess.SubprocessError, TypeError) as exc:
        raise ValueError("signature verification") from exc


def validate_inventory(root, manifest, policy):
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version
    artifacts = validate_manifest(manifest)
    by_id = {a["id"]: a for a in artifacts}
    try:
        actual = {p.name for p in root.iterdir()}
    except OSError as exc:
        raise ValueError("missing artifact storage") from exc
    expected = {a["file"] for a in artifacts}
    check(expected <= actual, "missing artifact")
    check(actual <= expected, "unexpected artifact")
    blobs, scripts = {}, set()
    for a in artifacts:
        check(a["source"] in policy["allowed_sources"], "unauthorized source")
        check(a["sha256"] not in policy["revoked_artifacts"], "revoked artifact")
        data = artifact_bytes(root / a["file"], a)
        if a["authenticity"] == "reviewed-unsigned":
            check(a["sha256"] in policy["unsigned_digests"], "unsigned artifact not reviewed")
        else:
            key = a["publisher_key"]
            check(key not in policy["revoked_keys"] and key in policy["publisher_keys"],
                  "untrusted or revoked publisher key")
            check(digest(policy["publisher_keys"][key].encode()) == key, "publisher key fingerprint")
            verify_signature(policy["publisher_keys"][key], data, a["publisher_signature"])
        deps = (inspect_collection(data, a["name"], a["version"]) if a["kind"] == "collection"
                else inspect_wheel(data, a))
        if a["kind"] == "wheel":
            names = wheel_entrypoints(data, a)
            check(not scripts.intersection(names), "wheel entry point collision")
            scripts.update(names)
        check(set(deps) == set(a["dependencies"]), "dependency metadata mismatch")
        for dep, spec in deps.items():
            check(dep in by_id, "missing dependency")
            if spec not in ("", "*"):
                check(Version(by_id[dep]["version"]) in SpecifierSet(spec), "dependency version")
        blobs[a["id"]] = data
    verify_import_ownership(artifacts, blobs)
    return blobs


CI_RESOLVER = "ada-ci-only-v1"


def verify_bundle(root, manifest, policy, approval, signature, policy_pin, *, now=None):
    verify_authenticated(root, manifest, policy, approval, signature, policy_pin, now=now)
    check(manifest["lock"]["resolver"] != CI_RESOLVER, "CI-only approval")
    verify_project_requirements(manifest)
    return digest(canonical(manifest))


def verify_authenticated(root, manifest, policy, approval, signature, policy_pin, *, now=None):
    validate_document("policy", policy)
    validate_document("approval", approval)
    verify_approval(manifest, policy, approval, signature, policy_pin, now=now)
    return validate_inventory(root, manifest, policy)


def verify_approval(manifest, policy, approval, signature, policy_pin, *, now=None):
    """Authenticate the envelope even in a container without the host installer."""
    fields(policy, ("schema_version", "epoch", "approval_key", "allowed_sources", "unsigned_digests",
                    "revoked_artifacts", "revoked_keys", "publisher_keys"))
    check(policy["schema_version"] == 1 and type(policy["epoch"]) is int and policy["epoch"] > 0,
          "policy version")
    check(valid_hash(policy_pin) and digest(canonical(policy)) == policy_pin, "policy pin")
    fields(approval, ("schema_version", "policy_sha256", "manifest_sha256", "epoch", "expires", "key_id"))
    check(approval["schema_version"] == 1 and approval["policy_sha256"] == policy_pin
          and approval["manifest_sha256"] == digest(canonical(manifest))
          and approval["epoch"] == policy["epoch"], "unapproved manifest or stale policy")
    check(type(approval["expires"]) is int and (time.time() if now is None else now) < approval["expires"],
          "approval expired")
    key_id = digest(policy["approval_key"].encode())
    check(approval["key_id"] == key_id and key_id not in policy["revoked_keys"], "revoked or wrong approval key")
    verify_signature(policy["approval_key"], canonical(approval), signature)


def verify_project_requirements(manifest, root=ROOT):
    """Require the declared controller and quality dependencies in the approved lock."""
    artifacts = {a["id"]: a for a in manifest["lock"]["artifacts"]}
    verify_collections(artifacts, root)
    verify_pins(artifacts, root, ("requirements.txt", "requirements-quality.lock"))


def verify_collections(artifacts, root):
    import yaml
    collections = yaml.safe_load((root / "requirements.yml").read_text())
    check(isinstance(collections, dict) and set(collections) == {"collections"},
          "unsupported collection requirements")
    for collection in collections["collections"]:
        item = artifacts.get("collection:" + collection["name"])
        check(item is not None and item["direct"] and item["version"] == collection["version"],
              "missing declared collection")


def verify_pins(artifacts, root, filenames):
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    declared = set()
    for filename in filenames:
        content = (root / filename).read_text().replace("\\\n", " ")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            requirement, *hashes = re.split(r"\s+--hash=sha256:", line)
            req = Requirement(requirement.strip())
            if req.marker and not req.marker.evaluate({"extra": ""}):
                continue
            pins = list(req.specifier)
            check(not req.url and not req.extras and len(pins) == 1
                  and pins[0].operator == "==" and "*" not in pins[0].version and hashes,
                  "unsupported controller requirement")
            declared.add("wheel:" + canonicalize_name(req.name))
            item = artifacts.get("wheel:" + canonicalize_name(req.name))
            check(item is not None and item["version"] == pins[0].version
                  and item["sha256"] in {h.strip() for h in hashes}, "missing declared wheel")
    return declared


def safe_directory(path):
    path = Path(path).absolute()
    for parent in (*reversed(path.parents), path):
        check(not parent.is_symlink(), "symlink directory")
        parent.mkdir(mode=0o700, exist_ok=True)
    st = path.stat()
    check(st.st_uid == os.geteuid() and not st.st_mode & 0o022, "untrusted storage permissions")
    return path


def publish(store, source, item):
    data = artifact_bytes(source, item)
    directory = safe_directory(Path(store) / "sha256")
    target = directory / item["sha256"]
    fd, temp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o444)
        try:
            os.link(temp, target, follow_symlinks=False)
        except FileExistsError:
            artifact_bytes(target, item)
        return target
    finally:
        os.unlink(temp)


def network_filter():
    """Export a kernel seccomp filter denying socket and alternate I/O creation."""
    library = ctypes.util.find_library("seccomp")
    check(library is not None, "network seccomp unavailable")
    lib = ctypes.CDLL(library, use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    context = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    check(context, "network seccomp initialization")
    stream = tempfile.TemporaryFile()
    try:
        for name in ("socket", "socketpair", "connect", "sendto", "sendmsg", "sendmmsg",
                     "socketcall", "io_uring_setup", "io_uring_enter", "io_uring_register", "pidfd_getfd"):
            number = lib.seccomp_syscall_resolve_name(name.encode())
            if number < 0:
                check(name not in ("socket", "connect", "io_uring_setup"), "missing seccomp syscall")
                continue
            check(lib.seccomp_rule_add(context, 0x00050001, number, 0) == 0,
                  "network seccomp rule")  # SCMP_ACT_ERRNO(EPERM)
        check(lib.seccomp_export_bpf(context, stream.fileno()) == 0, "network seccomp export")
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise
    finally:
        lib.seccomp_release(context)


def sandbox(command, writable, *, env=None, readonly=(), aliases=()):
    """Deny network and filesystem writes outside the explicitly staged directory."""
    writable = Path(writable).resolve()
    check(writable != Path("/") and writable.is_dir(), "sandbox directory")
    check(Path("/usr/bin/bwrap").is_file(), "network sandbox unavailable")
    environ = {"PATH": "/usr/bin:/bin", "HOME": str(writable), "TMPDIR": str(writable),
               "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    if env:
        environ.update(env)
    args = ["/usr/bin/bwrap", "--unshare-all", "--share-net", "--die-with-parent", "--new-session"]
    runtime_prefix = Path(sys.base_prefix).resolve()
    check(runtime_prefix != Path("/"), "unsafe runtime prefix")
    for path in ("/usr", "/bin", "/lib", "/lib64", "/etc/ld.so.cache",
                 "/etc/passwd", "/etc/group", str(runtime_prefix)):
        if Path(path).exists():
            args += ["--ro-bind", path, path]
    args += ["--bind", str(writable), str(writable)]
    for source, target in aliases:
        args += ["--ro-bind", str(source), str(target)]
    for path in map(str, readonly):
        args += ["--ro-bind", path, path]
    args += ["--dev", "/dev", "--proc", "/proc",
             "--remount-ro", "/", "--clearenv", "--chdir", str(writable)]
    for key, value in environ.items():
        args += ["--setenv", key, value]
    try:
        with network_filter() as filter_file:
            fd = filter_file.fileno()
            result = subprocess.run([*args, "--seccomp", str(fd), "--", *map(str, command)],
                                    stdin=subprocess.DEVNULL, pass_fds=(fd,), capture_output=True,
                                    timeout=600, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("sandbox unavailable or interrupted") from exc
    check(result.returncode == 0, "sandbox command failed: " + result.stderr.decode(errors="replace")[-1500:])
    return result.stdout


def sandbox_installed(command, stage, venv, *, env=None):
    return sandbox(command, stage, env=env, readonly=(venv,))


def source_revision():
    """Bind evidence to a clean source tree, never a caller-supplied label."""
    def git(*args):
        return subprocess.check_output(["git", "-C", ROOT, *args], text=True).strip()
    check(all(entry.startswith("H ") for entry in
              git("ls-files", "-v").splitlines()), "hidden source changes")
    check(not git("status", "--porcelain", "--untracked-files=normal"), "dirty source")
    return git("rev-parse", "--verify", "HEAD^{commit}")


def rename_noreplace(source, destination):
    libc = ctypes.CDLL(None, use_errno=True)
    check(hasattr(libc, "renameat2"), "atomic publication unavailable")
    result = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    check(result == 0, "atomic publication failed")


def collection_environment(stage, collection_path):
    return {"ANSIBLE_CONFIG": str(stage / "ansible.cfg"),
            "ANSIBLE_COLLECTIONS_PATH": str(collection_path),
            "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "false",
            "ANSIBLE_HOME": str(stage / "ansible-home")}


def verify_evidence(evidence, manifest, policy_pin, revision):
    fields(evidence, ("schema_version", "source_revision", "manifest_sha256", "policy_sha256",
                      "inventory_sha256", "installed_python", "invocation_id",
                      "executed_at_unix", "inventory"))
    check(evidence["schema_version"] == 1 and type(evidence["executed_at_unix"]) is int
          and evidence["executed_at_unix"] > 0, "evidence metadata")
    try:
        check(str(uuid.UUID(evidence["invocation_id"])) == evidence["invocation_id"], "evidence invocation")
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("evidence invocation") from exc
    artifacts = manifest["lock"]["artifacts"]
    check(evidence["inventory"] == sorted(a["id"] + "@" + a["version"] for a in artifacts)
          and isinstance(evidence["installed_python"], dict)
          and all(evidence["installed_python"].get(a["name"]) == a["version"]
                  for a in artifacts if a["kind"] == "wheel"), "evidence inventory")
    check(evidence["source_revision"] == revision, "evidence source")
    check(evidence["manifest_sha256"] == digest(canonical(manifest))
          and evidence["policy_sha256"] == policy_pin
          and evidence["inventory_sha256"] == digest(canonical(manifest["lock"]["artifacts"])),
          "evidence binding")


def validate_launcher_path(venv):
    # Shell trampolines support spaces and long paths. Reject characters
    # that cannot safely appear in our Python/shell polyglot header.
    path = str(venv / "bin/python")
    check(venv.is_absolute() and not any(ord(c) < 32 or c in "!'\\" for c in path),
          "unsupported launcher path")


def relocate_activation(script, final_venv):
    """Quote the virtual environment path for each generated shell script."""
    text = script.read_text()
    quoted = shlex.quote(str(final_venv))
    if script.name == "activate":
        text, count = re.subn(r"(?m)^(\s*(?:export )?VIRTUAL_ENV=)\$\(cygpath .*\)$",
                              lambda m: m[1] + "$(cygpath " + quoted + ")", text)
        text, plain = re.subn(r"(?m)^(\s*export VIRTUAL_ENV=)(?!\$\(cygpath ).*$",
                              lambda m: m[1] + quoted, text)
        check(count == 1 and plain == 1, "unsupported activation script")
    else:
        prefix = "setenv VIRTUAL_ENV " if script.name == "activate.csh" else "set -gx VIRTUAL_ENV "
        text, count = re.subn(r"(?m)^" + re.escape(prefix) + r".*$",
                              lambda m: prefix + quoted, text)
        check(count == 1, "unsupported activation script")
    script.write_text(text)


def relocate_launchers(venv, final_venv, stage):
    validate_launcher_path(venv)
    validate_launcher_path(final_venv)
    source_bin = str(venv / "bin")
    final_bin = str(final_venv / "bin")
    for script in (venv / "bin").iterdir():
        if not script.is_file() or script.is_symlink():
            continue
        if script.name in ("activate", "activate.csh", "activate.fish"):
            relocate_activation(script, final_venv)
            continue
        data = script.read_bytes()
        if b"\x00" in data:
            continue
        lines = data.splitlines(keepends=True)
        interpreter = None
        header_lines = 0
        if lines and lines[0].startswith(b"#!"):
            first = lines[0][2:].rstrip(b"\r\n").decode("utf-8", errors="surrogateescape")
            if first.startswith(source_bin + "/python"):
                interpreter, header_lines = first, 1
            elif first == "/bin/sh" and len(lines) >= 3 and lines[1].startswith(b"'''exec'"):
                fields = shlex.split(lines[1].decode("utf-8"))
                if len(fields) == 4 and fields[0] == "exec" and fields[2:] == ["$0", "$@"]:
                    interpreter, header_lines = fields[1], 3
        if interpreter and re.fullmatch(re.escape(source_bin) + r"/python(?:[0-9]+(?:\.[0-9]+)*)?", interpreter):
            final_python = final_bin + interpreter[len(source_bin):]
            header = ("#!/bin/sh\n'''exec' " + shlex.quote(final_python)
                      + ' "$0" "$@"\n' + "' '''\n").encode()
            script.write_bytes(header + b"".join(lines[header_lines:]))
        elif os.fsencode(stage) in data:
            script.write_bytes(data.replace(os.fsencode(stage), os.fsencode(final_venv.parent)))
    # Run the installed entry point at its final absolute location inside
    # the network-denied sandbox before making the generation visible.
    launcher = final_venv / "bin/ansible-galaxy"
    check((venv / "bin/ansible-galaxy").is_file(), "missing ansible launcher")
    sandbox([launcher, "--version"], stage, aliases=((venv, final_venv),))


def install(root, manifest, policy, approval, signature, policy_pin, destination, venv_dir="venv"):
    """Install a verified bundle into a new immutable generation; never replace an active one."""
    revision = source_revision()
    verify_bundle(root, manifest, policy, approval, signature, policy_pin)
    blobs = validate_inventory(root, manifest, policy)
    return _install_verified(blobs, manifest, policy_pin, destination, venv_dir, revision)


def _install_verified(blobs, manifest, policy_pin, destination, venv_dir, revision):
    from packaging.utils import canonicalize_name
    artifacts = manifest["lock"]["artifacts"]
    check(any(a["id"] == "wheel:ansible-core" for a in artifacts), "missing ansible-core")
    safe_path(venv_dir)
    check("/" not in venv_dir and venv_dir != "collections", "venv path")
    destination = Path(destination).absolute()
    validate_launcher_path(destination / venv_dir)
    parent = safe_directory(destination.parent)
    check(not destination.exists() and not destination.is_symlink(), "destination exists")
    stage = Path(tempfile.mkdtemp(prefix=".ada-stage-", dir=parent))
    try:
        wheelhouse = stage / "wheels"
        wheelhouse.mkdir()
        collections = []
        for a in artifacts:
            if a["kind"] == "wheel":
                (wheelhouse / a["file"]).write_bytes(blobs[a["id"]])
            else:
                file = stage / a["file"]
                file.write_bytes(blobs[a["id"]])
                collections.append(file)
        venv = stage / venv_dir
        sandbox([Path(sys.executable).resolve(), "-I", "-m", "venv", venv], stage)
        bootstrap = site_snapshot(venv)
        requirements = stage / "locked.txt"
        requirements.write_text("".join(f'{a["name"]}=={a["version"]} --hash=sha256:{a["sha256"]}\n'
            for a in artifacts if a["kind"] == "wheel"))
        python = venv / "bin/python"
        sandbox([python, "-I", "-B", "-m", "pip", "--isolated", "install", "--no-index",
                 "--only-binary=:all:", "--no-compile", "--require-hashes", "--find-links", wheelhouse,
                 "-r", requirements], stage)
        verify_installed_wheels(artifacts, blobs, venv, bootstrap)
        collection_path = stage / "collections"
        collection_path.mkdir()
        config = stage / "ansible.cfg"
        config.write_text("[defaults]\ncollections_scan_sys_path = false\n")
        env = collection_environment(stage, collection_path)
        if collections:
            sandbox_installed([python, "-I", "-B", "-c",
                     "from ansible.cli.galaxy import main; import sys; sys.exit(main())",
                     "collection", "install", "--offline", "--no-deps",
                     "-p", collection_path, *collections], stage, venv, env=env)
        installed = decode(sandbox_installed([python, "-I", "-B", "-c",
            "import importlib.metadata as m,json; print(json.dumps({d.metadata['Name']:d.version for d in m.distributions()}))"], stage, venv))
        normalized = {canonicalize_name(k): v for k, v in installed.items()}
        expected_wheels = {a["name"] for a in artifacts if a["kind"] == "wheel"}
        check(set(normalized) - expected_wheels <= {"pip", "setuptools"}, "unexpected installed wheel")
        verify_wheel_versions(normalized, artifacts)
        for a in artifacts:
            if a["kind"] == "collection":
                verify_installed_collection(blobs[a["id"]], a, collection_path)
        sandbox_installed([python, "-I", "-B", "-m", "pip", "--isolated", "check"], stage, venv)
        verify_installed_wheels(artifacts, blobs, venv, bootstrap)
        evidence = {"schema_version": 1, "manifest_sha256": digest(canonical(manifest)),
                    "policy_sha256": policy_pin, "source_revision": revision,
                    "inventory_sha256": digest(canonical(artifacts)),
                    "installed_python": normalized,
                    "invocation_id": str(uuid.uuid4()), "executed_at_unix": int(time.time()),
                    "inventory": sorted(a["id"] + "@" + a["version"] for a in artifacts)}
        verify_evidence(evidence, manifest, policy_pin, revision)
        (stage / "installation-evidence.json").write_bytes(canonical(evidence))
        relocate_launchers(venv, destination / venv_dir, stage)
        check(source_revision() == revision, "source revision changed")
        rename_noreplace(stage, destination)
        return evidence
    finally:
        if stage.exists():
            import shutil
            shutil.rmtree(stage)


def publish_bundle(root, manifest, policy, approval, signature, policy_pin, store):
    verify_bundle(root, manifest, policy, approval, signature, policy_pin)
    return {a["id"]: str(publish(store, root / a["file"], a))
            for a in manifest["lock"]["artifacts"]}


def restore_bundle(manifest, policy, approval, signature, policy_pin, store, destination):
    """Restore bytes only into quarantine, then revalidate current authorization."""
    validate_manifest(manifest)
    destination = Path(destination).absolute()
    parent = safe_directory(destination.parent)
    stage = Path(tempfile.mkdtemp(prefix=".ada-restore-", dir=parent))
    try:
        for artifact in manifest["lock"]["artifacts"]:
            source = Path(store) / "sha256" / artifact["sha256"]
            (stage / artifact["file"]).write_bytes(artifact_bytes(source, artifact))
        identity = verify_bundle(stage, manifest, policy, approval, signature, policy_pin)
        rename_noreplace(stage, destination)
        return {"manifest_sha256": identity, "state": "verified-restoration"}
    finally:
        if stage.exists():
            import shutil
            shutil.rmtree(stage)


def sbom(manifest):
    """CycloneDX inventory; vulnerability intelligence is explicitly unavailable."""
    artifacts = validate_manifest(manifest)
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
        "metadata": {"properties": [
            {"name": "ada:manifest:sha256", "value": digest(canonical(manifest))},
            {"name": "ada:vulnerability-intelligence", "value": "unavailable"}]},
        "components": [
            {"type": "library", "bom-ref": a["id"], "name": a["name"], "version": a["version"],
             "hashes": [{"alg": "SHA-256", "content": a["sha256"]}],
             "licenses": [{"license": {"name": a["license"]}}],
             "properties": [{"name": "ada:" + key, "value": str(a[key])} for key in
                            ("kind", "source", "platform", "provenance", "authenticity")]}
            for a in sorted(artifacts, key=lambda a: a["id"])],
        "dependencies": [{"ref": a["id"], "dependsOn": sorted(a["dependencies"])}
                         for a in sorted(artifacts, key=lambda a: a["id"])],
    }
