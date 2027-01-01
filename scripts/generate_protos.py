"""Verify the vendored SAPIENT schemas and regenerate their Python modules.

Run with the project's virtual-environment Python. No schema is rewritten and
no network access is needed. The manifest identifies the local source bytes;
it deliberately does not assert a verified upstream checkout commit.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PROTO_ROOT = ROOT / "proto"
MANIFEST = PROTO_ROOT / "schema_manifest.json"


def verify_schemas() -> list[Path]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    records = manifest["files"]
    expected = {record["path"]: record for record in records}
    if len(expected) != 17 or len(records) != 17:
        raise RuntimeError("The SAPIENT v2 manifest must identify exactly 17 schemas.")
    actual = {path.relative_to(PROTO_ROOT).as_posix(): path
              for path in PROTO_ROOT.rglob("*.proto")}
    if set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        raise RuntimeError(f"Schema file set differs from the manifest: missing={missing}, extra={extra}")
    for relative, path in sorted(actual.items()):
        content = path.read_bytes()
        record = expected[relative]
        if (hashlib.sha256(content).hexdigest() != record["sha256"]
                or len(content) != record["bytes"]):
            raise RuntimeError(f"Schema bytes differ from the manifest: {relative}")
    return [actual[relative] for relative in sorted(actual)]


def main() -> None:
    schemas = verify_schemas()
    try:
        import grpc_tools
    except ImportError as error:
        raise RuntimeError("Use the project environment with grpcio-tools installed.") from error
    google_include = Path(grpc_tools.__file__).resolve().parent / "_proto"
    if not (google_include / "google/protobuf/descriptor.proto").is_file():
        raise RuntimeError("The installed grpcio-tools package has no bundled Google protobuf includes.")
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    subprocess.run(
        [sys.executable, "-m", "grpc_tools.protoc", f"--proto_path={PROTO_ROOT}",
         f"--proto_path={google_include}", f"--python_out={ROOT}",
         *(str(path) for path in schemas)],
        cwd=ROOT, check=True, env=environment,
    )
    verify_schemas()
    for schema in schemas:
        relative = schema.relative_to(PROTO_ROOT)
        generated = ROOT / relative.with_name(relative.stem + "_pb2.py")
        if not generated.is_file():
            raise RuntimeError(f"Generated module is missing: {generated}")
    # A fresh interpreter checks the generated modules without stale descriptor
    # registrations from earlier imports in a build process.
    subprocess.run(
        [sys.executable, "-B", "-c",
         "from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage; "
         "assert SapientMessage.DESCRIPTOR.full_name == "
         "'sapient_msg.bsi_flex_335_v2_0.SapientMessage'"],
        cwd=ROOT, check=True, env=environment,
    )
    print("Verified 17 unchanged schemas; regenerated 17 Python modules and imported SapientMessage.")


if __name__ == "__main__":
    main()
