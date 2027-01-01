"""Build an untrusted candidate manifest from explicitly supplied local artifacts."""
import argparse
from pathlib import Path
import sys

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from . import assurance as ada


def build_candidate(root, descriptors, resolver):
    """Observe local bytes and metadata. This grants no approval or publisher trust."""
    ada.check(isinstance(descriptors, list) and descriptors, "candidate inventory")
    root = Path(root).absolute()
    ada.check(root.resolve() == root, "candidate symlink directory")
    artifacts, constraints = [], {}
    expected = set()
    for descriptor in descriptors:
        ada.fields(descriptor, ("id", "kind", "name", "version", "file", "source", "direct",
                                "license", "authenticity", "platform", "provenance"),
                   ("publisher_key", "publisher_signature"))
        name = ada.safe_path(descriptor["file"])
        ada.check("/" not in name and name not in expected, "candidate filename")
        expected.add(name)
        data = ada.bounded_read(root / name, ada.MAX_ARTIFACT)
        item = dict(descriptor, size=len(data), sha256=ada.digest(data))
        if item["kind"] == "collection":
            dependencies = ada.inspect_collection(data, item["name"], item["version"])
        else:
            ada.check(item["kind"] == "wheel", "candidate artifact kind")
            dependencies = ada.inspect_wheel(data, item)
        item["dependencies"] = sorted(dependencies)
        constraints[item["id"]] = dependencies
        artifacts.append(item)
    ada.check({p.name for p in root.iterdir()} == expected, "candidate inventory mismatch")
    lock = {"schema_version": 1, "resolver": resolver,
            "artifacts": sorted(artifacts, key=lambda a: a["id"])}
    manifest = {"schema_version": 1, "lock": lock, "lock_sha256": ada.digest(ada.canonical(lock))}
    ada.validate_manifest(manifest)
    by_id = {item["id"]: item for item in artifacts}
    for dependencies in constraints.values():
        for identity, constraint in dependencies.items():
            if constraint not in ("", "*"):
                ada.check(Version(by_id[identity]["version"]) in SpecifierSet(constraint),
                          "candidate dependency version")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", required=True, type=Path)
    parser.add_argument("--descriptors", required=True, type=Path)
    parser.add_argument("--resolver", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        descriptors = ada.decode(ada.bounded_read(args.descriptors, 8 * 1024 * 1024))
        manifest = build_candidate(args.artifacts, descriptors, args.resolver)
        with args.output.open("xb") as stream:
            stream.write(ada.canonical(manifest))
        print("Candidate written. Independent verification and approval are required.")
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(f"Candidate rejected: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
