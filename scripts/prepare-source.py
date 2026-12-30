#!/usr/bin/env python3
"""Turn Luanti's dedicated-server executable target into an Android shared library."""

import argparse
import re
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--bridge", type=Path, required=True)
    parser.add_argument("--library", required=True)
    args = parser.parse_args()

    cmake = args.source / "src" / "CMakeLists.txt"
    root_cmake = (args.source / "CMakeLists.txt").read_text()
    release_04 = all(re.search(rf"(?m)^\s*set\(VERSION_{part}\s+{value}\s*\)", root_cmake)
                     for part, value in (("MAJOR", 0), ("MINOR", 4)))
    android_header = args.source / "src" / "porting_android.h"
    android_header_text = android_header.read_text() if android_header.exists() else ""
    legacy_04 = "android_native_app_glue.h" in android_header_text and "getDisplaySize(" not in android_header_text
    legacy_without_chat = release_04 and not (args.source / "src" / "chat_interface.h").is_file()
    porting_header = (args.source / "src" / "porting.h").read_text()
    modern_android_dialogs = (
        android_header.exists()
        and "enum AndroidDialogState" in android_header_text
    )
    text = cmake.read_text()
    pattern = r"add_executable\(\$\{PROJECT_NAME\}server([^\n]*)\)"
    text, replacements = re.subn(
        pattern,
        r"add_library(${PROJECT_NAME}server SHARED\1)",
        text,
        count=1,
    )
    if replacements != 1:
        raise SystemExit("Unsupported Luanti server target layout")
    marker = "endif(BUILD_SERVER)"
    bridge_definitions = ";".join(
        name for enabled, name in (
            (modern_android_dialogs, "LUANET_ANDROID_DIALOG_ENUM"),
            (legacy_without_chat, "LUANET_LEGACY_WITHOUT_CHAT"),
            (legacy_without_chat and "path_cache" not in porting_header, "LUANET_LEGACY_WITHOUT_PATH_CACHE"),
        ) if enabled
    )
    define_bridge = (
        f'set_property(SOURCE "{args.bridge.as_posix()}" APPEND PROPERTY COMPILE_DEFINITIONS "{bridge_definitions}")'
        if bridge_definitions else ""
    )
    injection = f"""
\ttarget_sources(${{PROJECT_NAME}}server PRIVATE \"{args.bridge.as_posix()}\")
\ttarget_include_directories(${{PROJECT_NAME}}server PRIVATE \"${{CMAKE_CURRENT_SOURCE_DIR}}\" \"{(args.bridge.parent.parent / 'include').as_posix()}\")
\t{define_bridge}
\tif(ANDROID)
\t\ttarget_link_libraries(${{PROJECT_NAME}}server log)
\tendif()
\tset_target_properties(${{PROJECT_NAME}}server PROPERTIES OUTPUT_NAME \"{args.library}\")
"""
    if marker not in text:
        raise SystemExit("Unsupported Luanti BUILD_SERVER block")
    text = text.replace(
        "\tlist(APPEND common_SRCS porting_android.cpp)",
        "\t# LuaNet headless Android server provides porting_android replacements in the JNI bridge.",
    )
    text = text.replace(
        "\tset(common_SRCS ${common_SRCS} porting_android.cpp)",
        "\t# LuaNet headless Android server provides porting_android replacements in the JNI bridge.",
    )
    text = re.sub(
        r"(?m)^\tset\(PLATFORM_LIBS -lpthread( -lrt)? \$\{CMAKE_DL_LIBS\}\)$",
        "\tif(ANDROID)\n"
        "\t\tset(PLATFORM_LIBS ${CMAKE_DL_LIBS})\n"
        "\telse()\n"
        r"\t\tset(PLATFORM_LIBS -lpthread\1 ${CMAKE_DL_LIBS})" "\n"
        "\tendif()",
        text,
    )
    text = re.sub(
        r"\n\t\tCreateLegacyAlias\(minetestserver_alias[^\n]*\)",
        "\n\t\t# LuaNet builds the server as an Android shared library, not a legacy executable alias.",
        text,
    )
    text = text.replace(
        "\t\tset(PLATFORM_LIBS -lrt ${PLATFORM_LIBS})",
        "\t\tif(NOT ANDROID)\n\t\t\tset(PLATFORM_LIBS -lrt ${PLATFORM_LIBS})\n\t\tendif()",
    )
    cmake.write_text(text.replace(marker, injection + marker, 1))

    config_template = args.source / "src" / "cmake_config.h.in"
    if release_04 and config_template.is_file():
        config = config_template.read_text()
        fixed_config = config.replace('"CMAKE_BUILD_TYPE"', '" CMAKE_BUILD_TYPE "')
        if fixed_config != config:
            config_template.write_text(fixed_config)

    version_cpp = args.source / "src" / "version.cpp"
    if release_04 and version_cpp.is_file():
        version_cpp_text = version_cpp.read_text()
        if ("CMAKE_VERSION_GITHASH" in version_cpp_text and "cmake_config_githash.h" not in version_cpp_text
                and (args.source / "src" / "cmake_config_githash.h.in").is_file()):
            version_cpp.write_text(version_cpp_text.replace(
                '#include "config.h"\n', '#include "config.h"\n'
                '#if defined(USE_CMAKE_CONFIG_H) && !defined(CMAKE_VERSION_GITHASH)\n'
                '#include "cmake_config_githash.h"\n#endif\n', 1,
            ))

    helpers = args.source / "builtin" / "common" / "misc_helpers.lua"
    if helpers.exists():
        lua = helpers.read_text()
        old = '\treturn table.concat(list, delim)\nend\n\nassert(core.string_to_privs'
        if old in lua:
            helpers.write_text(lua.replace(old, '\ttable.sort(list)\n' + old, 1))

    main_cpp = args.source / "src" / "main.cpp"
    legacy_strings = args.source / "src" / "util" / "string.cpp"
    if legacy_strings.exists():
        strings = legacy_strings.read_text()
        # Pre-API-21 wchar shims override Bionic symbols and crash modern
        # libc++ initialization (mbtowc(nullptr, nullptr, 0)).
        for marker in ("const wchar_t* wide_chars", "std::string wide_to_narrow"):
            strings = re.sub(
                r"#ifdef __ANDROID__\n(\n?)" + re.escape(marker),
                lambda m: "#if defined(__ANDROID__) && __ANDROID_API__ < 21\n" + m[1] + marker,
                strings, count=1,
            )
        if "size_t inbuf_size = input.length() + 1;" in strings:
            # Old iconv wrappers fail with current Android's conversion backend.
            # Use locale-independent UTF-8/UTF-32 conversion on Android only.
            strings = '#include <codecvt>\n#include <locale>\n' + strings
            for signature, result, method, invalid in (
                ('std::wstring utf8_to_wide(const std::string &input)', 'std::wstring', 'from_bytes', 'L"<invalid UTF-8 string>"'),
                ('std::string wide_to_utf8(const std::wstring &input)', 'std::string', 'to_bytes', '"<invalid wstring>"'),
            ):
                pattern = re.escape(signature) + r'\n\{\n(.*?)\n\}'
                def convert_android(match):
                    return (signature + '\n{\n#ifdef __ANDROID__\n'
                            '\ttry {\n\t\tstd::wstring_convert<std::codecvt_utf8<wchar_t>> converter;\n'
                            '\t\treturn converter.' + method + '(input);\n'
                            '\t} catch (const std::range_error &) {\n\t\treturn ' + invalid + ';\n\t}\n'
                            '#else\n' + match.group(1) + '\n#endif\n}')
                strings, count = re.subn(pattern, convert_android, strings, count=1, flags=re.S)
                if count != 1:
                    raise SystemExit('Unsupported legacy UTF-8 conversion layout')
        legacy_strings.write_text(strings)
    if main_cpp.exists() and legacy_without_chat:
        # initializePaths already selects the app-owned profile. Do not invoke
        # the historical Android game's NativeActivity/SD-card bootstrap.
        original_main = main_cpp.read_text()
        headless_main = original_main.replace("\tporting::setExternalStorageDir(porting::jnienv);\n", "", 1)
        if headless_main != original_main:
            main_cpp.write_text(headless_main)
    if main_cpp.exists() and not legacy_without_chat:
        main = main_cpp.read_text()
        if "luanet_set_admin_chat_interface" not in main:
            if legacy_04 and '#include "chat_interface.h"' not in main:
                main = main.replace('#include "config.h"\n', '#include "config.h"\n#include "chat_interface.h"\n', 1)
            main = main.replace(
                '#include "chat_interface.h"\n',
                '#include "chat_interface.h"\n\n'
                'extern "C" void luanet_set_admin_chat_interface(ChatInterface *iface, const char *nick);\n'
                'extern "C" void luanet_clear_admin_chat_interface(ChatInterface *iface);\n',
                1,
            )
        no_curses_server = (
            "\t\ttry {\n"
            "\t\t\t// Create server\n"
            "\t\t\tServer server(game_params.world_path, game_params.game_spec, false,\n"
            "\t\t\t\tbind_addr, true);\n"
            "\t\t\tserver.start();\n\n"
            "\t\t\t// Run server\n"
            "\t\t\tvolatile auto &kill = *porting::signal_handler_killstatus();\n"
            "\t\t\tdedicated_server_loop(server, kill);\n\n"
            "\t\t} catch (const ModError &e) {"
        )
        luanet_server = (
            "\t\tChatInterface luanet_iface;\n"
            "\t\tstd::string luanet_admin_nick = g_settings->get(\"name\");\n"
            "\t\tif (luanet_admin_nick.empty())\n"
            "\t\t\tluanet_admin_nick = \"LuaNetAdmin\";\n"
            "\t\ttry {\n"
            "\t\t\t// Create server\n"
            "\t\t\tServer server(game_params.world_path, game_params.game_spec, false,\n"
            "\t\t\t\tbind_addr, true, &luanet_iface);\n"
            "\t\t\tluanet_set_admin_chat_interface(&luanet_iface, luanet_admin_nick.c_str());\n"
            "\t\t\tserver.start();\n\n"
            "\t\t\t// Run server\n"
            "\t\t\tvolatile auto &kill = *porting::signal_handler_killstatus();\n"
            "\t\t\tdedicated_server_loop(server, kill);\n"
            "\t\t\tluanet_clear_admin_chat_interface(&luanet_iface);\n\n"
            "\t\t} catch (const ModError &e) {"
        )
        legacy_no_curses_server = (
            "\t\ttry {\n"
            "\t\t\t// Create server\n"
            "\t\t\tServer server(game_params.world_path, game_params.game_spec, false,\n"
            "\t\t\t\tbind_addr, true);\n"
            "\t\t\tserver.init();\n"
            "\t\t\tserver.start();\n\n"
            "\t\t\t// Run server\n"
            "\t\t\tbool &kill = *porting::signal_handler_killstatus();\n"
            "\t\t\tdedicated_server_loop(server, kill);\n\n"
            "\t\t} catch (const ModError &e) {"
        )
        legacy_luanet_server = (
            "\t\tChatInterface luanet_iface;\n"
            "\t\tstd::string luanet_admin_nick = g_settings->get(\"name\");\n"
            "\t\tif (luanet_admin_nick.empty())\n"
            "\t\t\tluanet_admin_nick = \"LuaNetAdmin\";\n"
            "\t\ttry {\n"
            "\t\t\t// Create server\n"
            "\t\t\tServer server(game_params.world_path, game_params.game_spec, false,\n"
            "\t\t\t\tbind_addr, true, &luanet_iface);\n"
            "\t\t\tluanet_set_admin_chat_interface(&luanet_iface, luanet_admin_nick.c_str());\n"
            "\t\t\tserver.init();\n"
            "\t\t\tserver.start();\n\n"
            "\t\t\t// Run server\n"
            "\t\t\tbool &kill = *porting::signal_handler_killstatus();\n"
            "\t\t\tdedicated_server_loop(server, kill);\n"
            "\t\t\tluanet_clear_admin_chat_interface(&luanet_iface);\n\n"
            "\t\t} catch (const ModError &e) {"
        )
        socket_no_curses_server = no_curses_server.replace(
            "\t\t\t\tbind_addr, true);", "\t\t\t\t\tUDPSocket::Create(bind_addr), true);"
        )
        pre5_server = (
            "\t\ttry {\n"
            "\t\t\t// Create server\n"
            "\t\t\tServer server(game_params.world_path, game_params.game_spec, false,\n"
            "\t\t\t\tbind_addr.isIPv6(), true);\n"
            "\t\t\tserver.start(bind_addr);\n"
        )
        legacy_bind_arguments = next((
            arguments for arguments in ("bind_addr.isIPv6(), true", "bind_addr.isIPv6()")
            if pre5_server.replace("bind_addr.isIPv6(), true", arguments) in main
        ), None) if legacy_04 else None
        if legacy_bind_arguments:
            main = main.replace(
                pre5_server.replace("bind_addr.isIPv6(), true", legacy_bind_arguments),
                "\t\tChatInterface luanet_iface;\n"
                "\t\tstd::string luanet_admin_nick = g_settings->get(\"name\");\n"
                "\t\tif (luanet_admin_nick.empty())\n"
                "\t\t\tluanet_admin_nick = \"LuaNetAdmin\";\n"
                "\t\ttry {\n"
                "\t\t\tServer server(game_params.world_path, game_params.game_spec, false,\n"
                f"\t\t\t\t{legacy_bind_arguments}, &luanet_iface);\n"
                "\t\t\tluanet_set_admin_chat_interface(&luanet_iface, luanet_admin_nick.c_str());\n"
                "\t\t\tstruct LuaNetChatReset {\n"
                "\t\t\t\tChatInterface *iface;\n"
                "\t\t\t\t~LuaNetChatReset() { luanet_clear_admin_chat_interface(iface); }\n"
                "\t\t\t} luanet_chat_reset{&luanet_iface};\n"
                "\t\t\tserver.start(bind_addr);\n",
                1,
            )
        elif no_curses_server in main:
            main = main.replace(no_curses_server, luanet_server, 1)
        elif no_curses_server.replace("volatile auto &kill", "bool &kill") in main:
            main = main.replace(
                no_curses_server.replace("volatile auto &kill", "bool &kill"),
                luanet_server.replace("volatile auto &kill", "bool &kill"),
                1,
            )
        elif socket_no_curses_server in main:
            # Luanti 5.18 transfers an already-created UDP socket to Server.
            # Patch the no-curses path: Android never runs the terminal UI.
            main = main.replace(
                socket_no_curses_server,
                luanet_server.replace("bind_addr, true, &luanet_iface);",
                                      "UDPSocket::Create(bind_addr), true, &luanet_iface);"),
                1,
            )
        elif "UDPSocket::Create(bind_addr)" in main:
            raise SystemExit("Unsupported Luanti UDP socket server loop layout")
        elif legacy_no_curses_server in main:
            main = main.replace(legacy_no_curses_server, legacy_luanet_server, 1)
        else:
            # Older releases use the same structure but whitespace can differ.
            main = re.sub(
                r"\t\ttry \{\n"
                r"\t\t\t// Create server\n"
                r"\t\t\tServer server\(game_params\.world_path, game_params\.game_spec, false,\n"
                r"\t\t\t\tbind_addr, true\);\n"
                r"\t\t\tserver\.start\(\);\n\n"
                r"\t\t\t// Run server\n"
                r"\t\t\tvolatile auto &kill = \*porting::signal_handler_killstatus\(\);\n"
                r"\t\t\tdedicated_server_loop\(server, kill\);\n\n"
                r"\t\t\} catch \(const ModError &e\) \{",
                luanet_server,
                main,
                count=1,
            )
        if "luanet_set_admin_chat_interface(&luanet_iface" not in main and "g_term_console.setup(&iface, &kill, admin_nick);" in main:
            main = main.replace(
                "\t\t\tg_term_console.setup(&iface, &kill, admin_nick);\n\n"
                "\t\t\tg_term_console.start();",
                "\t\t\tg_term_console.setup(&iface, &kill, admin_nick);\n"
                "\t\t\tluanet_set_admin_chat_interface(&iface, admin_nick.c_str());\n\n"
                "\t\t\tg_term_console.start();",
                1,
            )
            main = main.replace(
                "\n\t\t// Tell the console to stop, and wait for it to finish,",
                "\n\t\tluanet_clear_admin_chat_interface(&iface);\n\n"
                "\t\t// Tell the console to stop, and wait for it to finish,",
                1,
            )
        if "luanet_set_admin_chat_interface(&luanet_iface" not in main:
            raise SystemExit("Unsupported Luanti headless dedicated server loop layout")
        main_cpp.write_text(main)

    if android_header.exists():
        header = android_header.read_text()
        header = re.sub(
            r"\n#ifndef SERVER\s*\n(float getDisplayDensity\(\);\s*\nv2u32 getDisplaySize\(\);)\s*\n#endif\s*\n",
            r"\n\1\n",
            header,
            count=1,
        )
        if legacy_04:
            header = header.replace(
                "namespace porting {",
                '#include "irr_v2d.h"\n\n'
                "namespace porting {\n"
                "float getDisplayDensity();\n"
                "v2u32 getDisplaySize();",
                1,
            )
        android_header.write_text(header)

    vector2d_header = args.source / "src" / "irr_v2d.h"
    if vector2d_header.exists():
        vector2d = vector2d_header.read_text()
        if "LuaNet vector2d hash" not in vector2d:
            vector2d = vector2d.replace(
                "#include <vector2d.h>\n",
                "#include <vector2d.h>\n\n#include <functional>\n",
                1,
            )
            hash2d = """

// LuaNet vector2d hash: libc++ does not provide std::hash for Irrlicht vectors.
namespace std {
template <>
struct hash<::v2s16> {
	size_t operator()(const ::v2s16 &value) const noexcept
	{
		return static_cast<size_t>(value.X) ^
				(static_cast<size_t>(value.Y) << 16);
	}
};
}
"""
            endif = vector2d.rfind("\n#endif") if "#define IRR_V2D_HEADER" in vector2d else -1
            vector2d = vector2d[:endif] + hash2d + vector2d[endif:] if endif >= 0 else vector2d + hash2d
            vector2d_header.write_text(vector2d)

    vector3d_header = args.source / "src" / "irr_v3d.h"
    if vector3d_header.exists():
        vector3d = vector3d_header.read_text()
        if "LuaNet vector3d hash" not in vector3d:
            vector3d = vector3d.replace(
                "#include <vector3d.h>\n",
                "#include <vector3d.h>\n\n#include <functional>\n",
                1,
            )
            if release_04:
                vector3d = vector3d.replace(
                    "#include <functional>\n",
                    "#include <functional>\n\n"
                    "namespace irr { namespace core {\n"
                    "template <> inline s16 roundingError<s16>() { return 0; }\n"
                    "}}\n",
                    1,
                )
            hash3d = """

// LuaNet vector3d hash: libc++ does not provide std::hash for Irrlicht vectors.
namespace std {
template <>
struct hash<::v3s16> {
	size_t operator()(const ::v3s16 &value) const noexcept
	{
		return static_cast<size_t>(value.X) ^
				(static_cast<size_t>(value.Y) << 16) ^
				(static_cast<size_t>(value.Z) << (sizeof(size_t) > 4 ? 32 : 1));
	}
};
}
"""
            endif = vector3d.rfind("\n#endif") if "#define IRR_V3D_HEADER" in vector3d else -1
            vector3d = vector3d[:endif] + hash3d + vector3d[endif:] if endif >= 0 else vector3d + hash3d
            vector3d_header.write_text(vector3d)

    # Lua 5.1 stores string bytes directly after TString. Android FORTIFY sees
    # the header as the complete object and aborts when strchr or memchr scans
    # into the trailing allocation. Walk the recorded length through a volatile
    # pointer so Clang cannot fold the bounded loop back into a fortified call.
    legacy_lua_gc_paths = ("lib/lua/src/lgc.c", "src/lua/src/lgc.c")
    for lua_gc_path in legacy_lua_gc_paths:
        legacy_lua_gc = args.source / lua_gc_path
        if not legacy_lua_gc.is_file():
            continue
        lua_gc = legacy_lua_gc.read_text()
        legacy_scan = (
            "{\n"
            "      const volatile char *luanet_mode = (const volatile char *)svalue(mode);\n"
            "      size_t luanet_mode_len = tsvalue(mode)->len;\n"
            "      weakkey = weakvalue = 0;\n"
            "      while (luanet_mode_len-- > 0) {\n"
            "        const char luanet_mode_byte = *luanet_mode++;\n"
            "        if (luanet_mode_byte == 'k') weakkey = 1;\n"
            "        if (luanet_mode_byte == 'v') weakvalue = 1;\n"
            "      }\n"
            "    }"
        )
        for old_scan in (
            "weakkey = (strchr(svalue(mode), 'k') != NULL);\n"
            "    weakvalue = (strchr(svalue(mode), 'v') != NULL);",
            "weakkey = (memchr(svalue(mode), 'k', tsvalue(mode)->len) != NULL);\n"
            "    weakvalue = (memchr(svalue(mode), 'v', tsvalue(mode)->len) != NULL);",
        ):
            lua_gc = lua_gc.replace(old_scan, legacy_scan)
        legacy_lua_gc.write_text(lua_gc)

    srp_cpp = args.source / "src" / "util" / "srp.cpp"
    if legacy_04 and srp_cpp.is_file():
        srp = srp_cpp.read_text()
        android_gmp = "#if USE_SYSTEM_GMP || defined (__ANDROID__) || defined (ANDROID)"
        srp_cpp.write_text(srp.replace(android_gmp, "#if USE_SYSTEM_GMP", 1))

    porting_cpp = args.source / "src" / "porting.cpp"
    if porting_cpp.exists():
        porting = porting_cpp.read_text()
        if release_04:
            affinity = "\treturn pthread_setaffinity_np(tid, sizeof(cpuset), &cpuset) == 0;"
            porting = porting.replace(affinity, "#if defined(__ANDROID__)\n"
                                      "\treturn false;\n#else\n" + affinity + "\n#endif", 1)
        linux_branch = "#elif defined(__linux__) || defined(__FreeBSD__) || defined(__NetBSD__) || defined(__DragonFly__)"
        if legacy_04:
            linux_branch = "#elif defined(__linux__)\n\nbool setSystemPaths()"
            if linux_branch not in porting:
                linux_branch = "#elif defined(linux) || defined(__linux)\n\nbool setSystemPaths()"
        if "extern bool setSystemPaths();" not in porting and linux_branch in porting:
            porting = porting.replace(
                linux_branch,
                "#elif defined(__ANDROID__)\n\n"
                "extern bool setSystemPaths(); // defined by LuaNet's headless Android bridge\n\n"
                f"{linux_branch}",
                1,
            )
        if legacy_04:
            path_decl = "" if "extern bool setSystemPaths();" in porting else "extern bool setSystemPaths();\n\n"
            porting = porting.replace(
                "void initializePaths()\n{\n#if RUN_IN_PLACE",
                path_decl + "void initializePaths()\n{\n#ifdef __ANDROID__\n"
                "\tsetSystemPaths();\n#elif RUN_IN_PLACE",
                1,
            )
        if legacy_without_chat and not android_header.exists():
            path_init = r"void initializePaths\(\)\n\{\n#(if|ifdef) RUN_IN_PLACE\n"
            porting, count = re.subn(
                path_init, lambda m: "extern bool setSystemPaths();\n\n"
                "void initializePaths()\n{\n#if defined(__ANDROID__)\n"
                "\tsetSystemPaths();\n#elif "
                + ("RUN_IN_PLACE" if m[1] == "if" else "defined(RUN_IN_PLACE)") + "\n",
                porting,
            )
            if count != 1:
                raise SystemExit("Unsupported early Minetest path initialization")
        porting_cpp.write_text(porting)

    if legacy_without_chat:
        jthread_cpp = args.source / "src" / "jthread" / "pthread" / "jthread.cpp"
        if jthread_cpp.is_file():
            jthread = jthread_cpp.read_text()
            old_cancel = "\tpthread_cancel(threadid);"
            if old_cancel in jthread:
                # The engine slot is a separate process. If its normal stop
                # fails, terminate the slot rather than leave a detached
                # worker accessing an object that is about to be destroyed.
                jthread_cpp.write_text(jthread.replace(
                    old_cancel, "#ifdef __ANDROID__\n\tabort();\n#else\n"
                    + old_cancel + "\n#endif", 1,
                ))
        socket_cpp = args.source / "src" / "socket.cpp"
        if socket_cpp.is_file():
            socket = socket_cpp.read_text()
            if "void UDPSocket::Bind(unsigned short port)" in socket:
                wildcard = "address.sin_addr.s_addr = INADDR_ANY;"
                if socket.count(wildcard) != 1:
                    raise SystemExit("Unsupported early Minetest UDP bind; cannot guarantee loopback")
                socket_cpp.write_text(socket.replace(
                    wildcard, "address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);", 1,
                ))

    server_header = args.source / "src" / "server.h"
    if server_header.exists():
        server = server_header.read_text()
        server = server.replace(
            "return std::hash<v3s16>()(p.first) ^ p.second;",
            "return static_cast<size_t>(p.first.X) ^\n"
            "\t\t\t\t\t(static_cast<size_t>(p.first.Y) << 16) ^\n"
            "\t\t\t\t\t(static_cast<size_t>(p.first.Z) << (sizeof(size_t) > 4 ? 32 : 1)) ^\n"
            "\t\t\t\t\tstatic_cast<size_t>(p.second);",
        )
        server_header.write_text(server)


if __name__ == "__main__":
    main()
