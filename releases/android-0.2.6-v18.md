# LuaNet Android 0.2.6 — Luanti 5.18.0 source

This record covers the on-demand `engine_5_18_0` module in LuaNet Android
0.2.6 (versionCode 18). It does not cover the Android app or the other engine
modules in that bundle.

- [Source archive and SHA-256](https://github.com/NovaX-Collective/LuaNet-Engine/releases/tag/v0.2.6)
- LuaNet native build source: `30d2c0099d5136dbad5d130588278b5f37496c17`
- Luanti 5.18.0 upstream: `e8f12bf1b93245cfc479ea21787beb1ec472cce9`
- Toolchain: Android NDK r27d (`27.3.13750724`), Clang 18.0.4,
  Android API 29, Release, shared C++ runtime.
- [Upstream dependency build recipes](https://github.com/luanti-org/luanti_android_deps/tree/50689cf885e20fd89b08a4a8bd84030d8830a7c2).
  The original `deps-lite.zip` asset was `728933783`; its SHA-256 is
  `ceb652494184b75085b5fbf232bc59da347b1c4fea119f300e9f40a16b3aeed8`.
  The rolling upstream release no longer serves that asset. For an exact
  rebuild, do not substitute the current archive. Verify the original archive
  and pass its extracted directory as `ANDROID_DEPS_ROOT`.

The source archive contains the pinned Luanti tree, applied native source
changes, LuaNet's LGPL bridge, build scripts, dependency pins and license
notices. The upstream Android example keystore and associated application
packaging file are omitted; neither is used to build this native library.
The archive contains no Android app bundle.

All three native builds were reproduced byte for byte after stripping with
the original toolchain. The build directory names were preserved for this
comparison because the binary embeds source paths in diagnostic strings.
All 175 files in the shipped `builtin.zip` also matched the source archive.

| Library ABI | SHA-256 in the release bundle |
| --- | --- |
| arm64-v8a | `051598c06e111896c186dd52d75f013949979cf4a2e804b69b33224ad5f4b5c5` |
| armeabi-v7a | `dbef54165e9040154bec0bc99f981d14e9bdcdfa1f81ed9ee9cb65bdc1c82771` |
| x86_64 | `e7db1912bea0b73e1d6dd370a1bcf04c03721d1c52d33e9644f6345c39e2a581` |
