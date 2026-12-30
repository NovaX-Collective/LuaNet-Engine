#!/usr/bin/env python3
import json
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1]
repo = root.parent
catalog = json.loads((root / "catalog.json").read_text())
engines = catalog["engines"]
assert catalog["abis"] == ["arm64-v8a", "armeabi-v7a", "x86_64"]
assert len(engines) == 20
assert engines[-1]["version"] == "5.18.1"
assert len({item["version"] for item in engines}) == len(engines)
assert len({item["library"] for item in engines}) == len(engines)
for item in engines:
    assert re.fullmatch(r"[0-9a-f]{40}", item["commit"])
    assert item["tag"] == item["version"]
android_catalog = repo / "android/app/src/main/java/net/novax/luanet/domain/EngineCatalog.kt"
if android_catalog.exists():
    text = android_catalog.read_text()
    releases = re.findall(
        r'EngineRelease\("([^"]+)",\s*\d+,\s*\d+,\s*"([^"]+)",\s*([^)]+)\)',
        text,
    )
    assert len(releases) == len(engines), "Android EngineCatalog release count diverges"
    by_version = {item["version"]: item for item in engines}
    for version, library, module in releases:
        assert version in by_version, f"Android declares unknown engine {version}"
        expected = by_version[version]
        assert library == expected["library"], f"Android library mismatch for {version}: {library} != {expected['library']}"
        expected_module = f'"engine_{version.replace(".", "_")}"'
        assert module.strip() == expected_module, f"Engine {version} must use its own on-demand module"
gradle_build = repo / "android/app/build.gradle.kts"
if gradle_build.exists():
    text = gradle_build.read_text()
    expected_libraries = {f'lib{item["library"]}.so' for item in engines}
    declared_libraries = set(re.findall(r'"(libluanet_engine_[^"]+\.so)"', text))
    missing = sorted(expected_libraries - declared_libraries)
    assert not missing, f"Gradle release native check misses: {', '.join(missing)}"
    assert '"libfrpc.so"' in text, "Gradle release native check must require FRP client"
android_root_build = repo / "android/build.gradle.kts"
if android_root_build.exists():
    text = android_root_build.read_text()
    assert "engine-feature-install-time-manifest.xml" not in text, "Engines must not be install-time features"
    assert "engine-feature-manifest.xml" in text, "Engines must use Play on-demand delivery"
    base_runtimes = list((repo / "android/app/src/main/assets/engine-runtime").glob("*/builtin.zip"))
    assert not base_runtimes, "The Android base module must not bundle an engine runtime"
    for item in engines:
        version = item["version"]
        module = repo / "android/engine_features" / f"engine_{version.replace('.', '_')}" / "build.gradle.kts"
        runtime = repo / "android/engine_legacy/src/main/assets/engine-runtime" / version / "builtin.zip"
        assert module.is_file(), f"Missing Play feature module for {version}"
        assert runtime.is_file(), f"Missing on-demand runtime for {version}"
print(f"validated {len(engines)} pinned Luanti engines")
