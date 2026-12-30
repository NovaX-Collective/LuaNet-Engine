#!/usr/bin/env python3
"""Bundle Luanti builtin runtime assets for Android server profiles.

The Android bridge sets Luanti's share path to each server profile directory.
That keeps profiles isolated, but it also means every profile needs the engine
`builtin/` Lua runtime next to its world data before the native server starts.

This script downloads official Luanti source archives and writes compact
`builtin.zip` assets consumed by OrchestratorService.
"""

from __future__ import annotations

import argparse
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path


VERSIONS = [
    "5.0.1",
    "5.1.1",
    "5.2.0",
    "5.3.0",
    "5.4.1",
    "5.5.1",
    "5.6.1",
    "5.7.0",
    "5.8.0",
    "5.9.1",
    "5.10.0",
    "5.11.0",
    "5.12.0",
    "5.13.0",
    "5.14.0",
    "5.15.2",
    "5.16.1",
    "5.17.0",
    "5.18.0",
    "5.18.1",
]

SOURCE_URLS = [
    "https://github.com/luanti-org/luanti/archive/refs/tags/{version}.tar.gz",
    "https://github.com/minetest/minetest/archive/refs/tags/{version}.tar.gz",
]


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def download(version: str, cache_dir: Path) -> Path:
    archive = cache_dir / f"{version}.tar.gz"
    if archive.is_file() and archive.stat().st_size > 1024:
        return archive

    for template in SOURCE_URLS:
        url = template.format(version=version)
        print(f"{version}: download {url}", flush=True)
        result = subprocess.run(
            ["curl", "-fL", "--retry", "3", "--connect-timeout", "20", "-o", str(archive), url],
            check=False,
        )
        if result.returncode == 0 and archive.is_file() and archive.stat().st_size > 1024:
            return archive

    raise RuntimeError(f"Unable to download Luanti source archive for {version}")


def write_builtin_zip(version: str, archive: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar, zipfile.ZipFile(
        destination,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as zip_out:
        files = 0
        for member in tar:
            parts = Path(member.name).parts
            if len(parts) < 2 or parts[1] != "builtin":
                continue
            archive_name = "/".join(parts[1:])
            if member.isdir():
                zip_out.writestr(zipfile.ZipInfo(archive_name.rstrip("/") + "/"), b"")
                continue
            if not member.isfile():
                continue
            source = tar.extractfile(member)
            if source is None:
                continue
            info = zipfile.ZipInfo(archive_name)
            info.external_attr = 0o644 << 16
            data = source.read()
            if version in ("5.0.1", "5.1.1") and archive_name == "builtin/common/misc_helpers.lua":
                # LuaJIT does not guarantee pairs() order. Keep the upstream
                # privilege serialization self-test valid deterministically.
                old = b"\treturn table.concat(list, delim)\nend\n\nassert(core.string_to_privs"
                new = b"\ttable.sort(list)\n\treturn table.concat(list, delim)\nend\n\nassert(core.string_to_privs"
                if old not in data:
                    raise RuntimeError(f"Unsupported {version} privilege serializer")
                data = data.replace(old, new, 1)
            zip_out.writestr(info, data)
            files += 1

    if files == 0:
        raise RuntimeError(f"No builtin files found in {archive}")
    print(f"{version}: wrote {destination} ({destination.stat().st_size} bytes)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="append", choices=VERSIONS,
                        help="Bundle only these versions (repeatable). Defaults to the full catalog.")
    parser.add_argument("--output-root", type=Path,
                        default=repo_root() / "android/engine_legacy/src/main/assets/engine-runtime")
    args = parser.parse_args()
    legacy_output_root = args.output_root
    legacy_output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="luanet-runtime-source-") as temporary:
        cache_dir = Path(temporary)
        for version in args.version or VERSIONS:
            archive = download(version, cache_dir)
            write_builtin_zip(version, archive, legacy_output_root / version / "builtin.zip")


if __name__ == "__main__":
    main()
