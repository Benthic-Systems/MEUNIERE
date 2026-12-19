"""Generate and verify the D-6 tool-hash manifest (offline only).

D-6 freezes the live D-2 procedure and tools.  This tool records the
SHA-256 of explicitly listed tool files, configuration files and the
rendered D-2 plan in one manifest, and later verifies that a tree still
matches it.  It establishes FILE INTEGRITY ONLY: it grants no
authorization, and Stage-A and D-2 remain separate, withheld decisions.

No VM, adb, socket, subprocess or capture is used.  Stdlib only.

Usage:
    python tools/d6_manifest.py generate --root REPO --manifest d6.json \\
        --tool zerosail_driver/live.py --tool zerosail_driver/transport.py \\
        --config config/example-fixed-slot.json --plan out/d2-plan.json
    python tools/d6_manifest.py verify --root REPO --manifest d6.json

Exit codes: 0 success, 1 any manifest or verification error (fail closed),
2 argparse usage error.
"""

import argparse
import hashlib
import json
import os
import posixpath
import sys
import tempfile

SCHEMA_VERSION = "d6-tool-manifest/1"
ROLES = ("tool", "config", "plan")
ENTRY_KEYS = frozenset(("path", "role", "sha256", "size"))
_CHUNK = 1 << 20


class ManifestError(ValueError):
    """Raised for any generator/verifier error (fail closed)."""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_hex64(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _is_size(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _normal_root(root):
    try:
        root = os.fspath(root)
    except TypeError:
        raise ManifestError("root must be a filesystem path")
    if isinstance(root, bytes):
        root = os.fsdecode(root)
    if not root.strip():
        raise ManifestError("root must be a non-empty path")
    return os.path.normpath(os.path.abspath(root))


def _resolve_under_root(root, path):
    """Resolve ``path`` (absolute or root-relative) and require it inside root.

    Returns ``(real_abs_path, relative_posix_path)``.  Symlinks are followed,
    so a link that points outside the declared root is rejected.
    """
    root_real = os.path.realpath(root)
    candidate = path if os.path.isabs(path) else os.path.join(root_real, path)
    real = os.path.realpath(os.path.abspath(candidate))
    try:
        common = os.path.commonpath([root_real, real])
    except ValueError:
        raise ManifestError("path %r is on a different drive than root %r"
                            % (path, root_real))
    if os.path.normcase(common) != os.path.normcase(root_real):
        raise ManifestError("path %r is outside the declared root %r"
                            % (path, root_real))
    rel = os.path.relpath(real, root_real)
    if rel == os.curdir:
        raise ManifestError("path %r is the declared root itself" % (path,))
    return real, rel.replace(os.sep, "/")


def _file_entry(root, path, role):
    if role not in ROLES:
        raise ManifestError("unknown role %r (expected one of %s)"
                            % (role, list(ROLES)))
    real, rel = _resolve_under_root(root, path)
    if not os.path.isfile(real):
        raise ManifestError("missing file: %r (resolved to %r)" % (path, real))
    return {"path": rel, "role": role, "sha256": sha256_file(real),
            "size": os.path.getsize(real)}


def generate_manifest(root, items):
    """Build the manifest document for ``items`` = [(role, path), ...].

    Every item is resolved and hashed before anything is written.  Any
    missing file, duplicate path, unknown role or path outside the root
    aborts with ManifestError and no partial manifest.
    """
    if not isinstance(items, list) or not items:
        raise ManifestError("nothing to record: list at least one file")
    root_norm = _normal_root(root)
    if not os.path.isdir(root_norm):
        raise ManifestError("root is not a directory: %r" % root_norm)
    entries = {}
    for role, path in items:
        entry = _file_entry(root_norm, path, role)
        key = os.path.normcase(entry["path"])
        if key in entries:
            raise ManifestError("duplicate entry for %r (already recorded as %r)"
                                % (entry["path"], entries[key]["role"]))
        entries[key] = entry
    return {
        "schema_version": SCHEMA_VERSION,
        "root": root_norm,
        "entries": [entries[k] for k in sorted(entries)],
    }


def _check_manifest_collision(manifest, target):
    """Refuse a manifest path that aliases any recorded input file.

    Covers the same path, symlink aliases (realpath) and hard links
    (os.path.samefile, which compares file identity, not names).
    """
    root = manifest.get("root")
    aliases = set()
    for entry in manifest.get("entries") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        input_path = os.path.join(root, entry["path"])
        if os.path.normcase(os.path.realpath(target)) == os.path.normcase(
                os.path.realpath(input_path)):
            aliases.add(entry["path"])
            continue
        try:
            if os.path.exists(target) and os.path.samefile(target, input_path):
                aliases.add(entry["path"])
        except OSError:
            pass
    if aliases:
        raise ManifestError(
            "manifest path %r aliases recorded input file(s): %s"
            % (target, ", ".join(sorted(aliases))))


def write_manifest(manifest, path):
    target = os.path.abspath(os.fspath(path))
    if os.path.isdir(target):
        raise ManifestError("manifest path is a directory: %r" % (target,))
    _check_manifest_collision(manifest, target)
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    directory = os.path.dirname(target) or os.curdir
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(target) + ".",
                                  suffix=".tmp", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, target)
        tmp = None
    except OSError as exc:
        raise ManifestError("cannot write manifest %r: %s: %s"
                            % (target, type(exc).__name__, exc)) from exc
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _check_entry(entry, index, seen):
    errors = []
    label = "entries[%d]" % index
    if not isinstance(entry, dict):
        return ["%s: expected an object" % label]
    if set(entry) != ENTRY_KEYS:
        errors.append("%s: keys must be exactly %s, got %s"
                      % (label, sorted(ENTRY_KEYS), sorted(entry)))
        return errors
    path = entry["path"]
    if not isinstance(path, str) or not path.strip():
        errors.append("%s: path must be a non-empty string" % label)
        return errors
    if "\\" in path:
        errors.append("%s: path %r must use '/' separators" % (label, path))
    if os.path.isabs(path) or path.startswith("/"):
        errors.append("%s: path %r must be relative to the root" % (label, path))
    normalized = posixpath.normpath(path)
    if normalized != path:
        errors.append("%s: path %r is not normalized (expected %r)"
                      % (label, path, normalized))
    if normalized == ".." or normalized.startswith("../"):
        errors.append("%s: path %r escapes the root" % (label, path))
    key = os.path.normcase(normalized)
    if key in seen:
        errors.append("%s: duplicate entry for %r (already at entries[%d])"
                      % (label, normalized, seen[key]))
    else:
        seen[key] = index
    if entry["role"] not in ROLES:
        errors.append("%s: unknown role %r (expected one of %s)"
                      % (label, entry["role"], list(ROLES)))
    if not _is_hex64(entry["sha256"]):
        errors.append("%s: sha256 must be 64 lowercase hex characters" % label)
    if not _is_size(entry["size"]):
        errors.append("%s: size must be a non-negative integer" % label)
    return errors


def verify_manifest(root, manifest):
    """Return a list of errors for ``manifest`` against ``root`` (empty = OK)."""
    errors = []
    if not isinstance(manifest, dict):
        return ["manifest root must be a JSON object"]
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version must be %r, got %r"
                      % (SCHEMA_VERSION, manifest.get("schema_version")))
    recorded_root = manifest.get("root")
    if not isinstance(recorded_root, str) or not recorded_root.strip():
        errors.append("manifest root missing/invalid")
    else:
        try:
            root_norm = _normal_root(root)
        except ManifestError as exc:
            return errors + [str(exc)]
        if os.path.normcase(os.path.normpath(recorded_root)) != os.path.normcase(root_norm):
            errors.append("declared root %r does not match the given root %r"
                          " (regenerate the manifest for this tree)"
                          % (recorded_root, root_norm))
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        errors.append("entries must be a non-empty list")
        return errors
    if not os.path.isdir(root):
        return errors + ["root is not a directory: %r" % (root,)]
    seen = {}
    for index, entry in enumerate(entries):
        entry_errors = _check_entry(entry, index, seen)
        errors.extend(entry_errors)
        if entry_errors or not isinstance(entry, dict):
            continue
        try:
            real, rel = _resolve_under_root(root, entry["path"])
        except ManifestError as exc:
            errors.append("entries[%d]: %s" % (index, exc))
            continue
        if os.path.normcase(rel) != os.path.normcase(entry["path"]):
            errors.append("entries[%d]: path %r resolves to %r"
                          " (symlink or non-canonical)" % (index, entry["path"], rel))
            continue
        if not os.path.isfile(real):
            errors.append("entries[%d]: missing file %r" % (index, entry["path"]))
            continue
        size = os.path.getsize(real)
        if size != entry["size"]:
            errors.append("entries[%d]: size mismatch for %r (%d != %d)"
                          % (index, entry["path"], size, entry["size"]))
        digest = sha256_file(real)
        if digest != entry["sha256"]:
            errors.append("entries[%d]: sha256 mismatch for %r (%s != %s)"
                          % (index, entry["path"], digest, entry["sha256"]))
    return errors


def load_manifest(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        raise ManifestError("manifest not found: %r" % (path,))
    except (OSError, ValueError) as exc:
        raise ManifestError("cannot read manifest %r: %s: %s"
                            % (path, type(exc).__name__, exc))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="D-6 tool-hash manifest generator/verifier "
                    "(offline; establishes file integrity only, not authorization).")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="hash listed files into a manifest")
    gen.add_argument("--root", required=True)
    gen.add_argument("--manifest", required=True)
    gen.add_argument("--tool", action="append", default=[])
    gen.add_argument("--config", action="append", default=[])
    gen.add_argument("--plan", action="append", default=[])

    ver = commands.add_parser("verify", help="re-hash and compare against a manifest")
    ver.add_argument("--root", required=True)
    ver.add_argument("--manifest", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            items = ([("tool", path) for path in args.tool]
                     + [("config", path) for path in args.config]
                     + [("plan", path) for path in args.plan])
            manifest = generate_manifest(args.root, items)
            write_manifest(manifest, args.manifest)
            print("OK: wrote %d entries to %s"
                  % (len(manifest["entries"]), args.manifest))
            return 0
        errors = verify_manifest(args.root, load_manifest(args.manifest))
        if errors:
            for error in errors:
                print("ERROR: " + error, file=sys.stderr)
            return 1
        print("OK: manifest verified against %s" % _normal_root(args.root))
        return 0
    except ManifestError as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
