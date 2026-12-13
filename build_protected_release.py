"""
build_protected_release.py — Commercial Packaging, OTA Patch & 1-Click Installer Builder for MuseRouter.

Steps:
1. Compile src/muse2api/**/*.py -> dist_release/app/muse2api/**/*.pyc (optimize=2, ZERO .py shipped).
2. Copy src/muse2api/web/, version.json, start_muserouter.bat, and clean customer .env/.env.example.
3. Bundle Python 3.11 Portable (from D:\\HTMedia\\autobot\\python_embedded) + MuseRouter runtime
   dependencies (from .venv/Lib/site-packages) into dist_release/python/.
4. Security & smoke verification:
   - ZERO .py files under dist_release/app/
   - ZERO secrets (data/, tunnel_token, accounts.json, api_key, etc.) in dist_release/
   - dist_release/python/python.exe imports muse2api.app & muse2api.licensing cleanly (exit code 0)
5. Build cumulative OTA patch zip + version.json into D:\\htmedia-key-dev\\updates\\muserouter\\.
6. Compile MuseRouter_Setup.exe via Inno Setup 6 (ISCC.exe) and copy to Desktop + updates/muserouter/.
"""

from __future__ import annotations

import hashlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = Path(__file__).resolve().parent
SRC_PKG_DIR = BASE_DIR / "src" / "muse2api"
DIST_DIR = BASE_DIR / "dist_release"
RELEASE_DIR = BASE_DIR / "release"
VENV_SITE_PACKAGES = BASE_DIR / ".venv" / "Lib" / "site-packages"

PYTHON_EMBEDDED_SRC = Path(r"D:\HTMedia\autobot\python_embedded")
UPDATES_OUT_DIR = Path(r"D:\htmedia-key-dev\updates\muserouter")
DESKTOP_DIR = Path(os.environ.get("USERPROFILE", r"C:\Users\hang thu")) / "Desktop"

ISCC_CANDIDATES = [
    Path(r"C:\Users\hang thu\AppData\Local\Programs\Inno Setup 6\ISCC.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]

# Exact filenames (lowercased) that must NEVER appear in dist_release or OTA patch
FORBIDDEN_FILENAMES = {
    "accounts.json",
    "license.json",
    "keys.json",
    "tasks.json",
    "tasks.db",
    "tasks.db-shm",
    "tasks.db-wal",
    "resources.json",
    "proxies.json",
    "api_key",
    "admin_key",
    "tunnel_token",
    "token.json",
    "credentials.json",
    "requests.db",
    "license.db",
    "studio_settings.json",
    "projects_registry.json",
    "studio.log",
}

FORBIDDEN_EXTENSIONS = {
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
}

# Dev/test/build/editable entries in .venv/Lib/site-packages that should NOT be bundled
EXCLUDED_SITE_PREFIXES = (
    "_pytest",
    "pytest",
    "pluggy",
    "iniconfig",
    "pygments",
    "pip",
    "setuptools",
    "pkg_resources",
    "_distutils_hack",
    "distutils-precedence",
    "_editable_impl_muse2api",
    "muse2api-",
    "__pycache__",
)
EXCLUDED_SITE_EXACT = {
    "py.py",
}


def load_version_info() -> dict[str, str]:
    vpath = BASE_DIR / "version.json"
    if not vpath.is_file():
        raise FileNotFoundError(f"Missing {vpath}")
    data = json.loads(vpath.read_text(encoding="utf-8"))
    version = str(data.get("version") or "").strip()
    if not version:
        raise ValueError("version.json missing 'version'")
    return {
        "version": version,
        "updated_at": str(data.get("updated_at") or "2026-12-10").strip(),
        "changelog": str(data.get("changelog") or "").strip(),
    }


def write_crlf(path: Path, text: str) -> None:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
    crlf = normalized.replace("\n", "\r\n")
    path.write_bytes(crlf.encode("utf-8"))


def clean_dist_dir() -> None:
    if DIST_DIR.exists():
        print(f"[*] Cleaning existing {DIST_DIR.name}/ ...")
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[OK] Created clean {DIST_DIR}")


def compile_muse2api_package() -> int:
    """Compile all src/muse2api/**/*.py -> dist_release/app/muse2api/**/*.pyc (optimize=2)."""
    print("\n[*] Compiling src/muse2api/**/*.py -> dist_release/app/muse2api/**/*.pyc (optimize=2) ...")
    if sys.version_info[:2] != (3, 11):
        raise RuntimeError(
            f"Build must run with Python 3.11 to match embedded runtime; got {sys.version}"
        )

    dst_pkg = DIST_DIR / "app" / "muse2api"
    dst_pkg.mkdir(parents=True, exist_ok=True)
    compiled = 0

    for py_file in sorted(SRC_PKG_DIR.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        rel = py_file.relative_to(SRC_PKG_DIR)
        target_pyc = dst_pkg / rel.with_suffix(".pyc")
        target_pyc.parent.mkdir(parents=True, exist_ok=True)
        dfile = f"muse2api/{rel.as_posix()}"
        py_compile.compile(
            str(py_file),
            cfile=str(target_pyc),
            dfile=dfile,
            doraise=True,
            optimize=2,
        )
        compiled += 1

    print(f"[OK] Compiled {compiled} Python modules into bytecode (.pyc).")
    return compiled


def copy_web_and_assets() -> None:
    print("\n[*] Copying web assets, version.json, and commercial launcher ...")
    web_src = SRC_PKG_DIR / "web"
    web_dst = DIST_DIR / "app" / "muse2api" / "web"
    if not web_src.is_dir():
        raise FileNotFoundError(f"Missing {web_src}")
    shutil.copytree(web_src, web_dst, dirs_exist_ok=True)
    print(f"  [+] Copied web/ -> {web_dst.relative_to(DIST_DIR)}")

    shutil.copy2(BASE_DIR / "version.json", DIST_DIR / "version.json")
    print("  [+] Copied version.json")

    bat_src = BASE_DIR / "start_muserouter.bat"
    if not bat_src.is_file():
        raise FileNotFoundError(f"Missing {bat_src}")
    write_crlf(DIST_DIR / "start_muserouter.bat", bat_src.read_text(encoding="utf-8"))
    print("  [+] Copied start_muserouter.bat (CRLF)")


def generate_integrity_signature() -> Path:
    print("\n[*] Generating signed code integrity manifest (app/.app_integrity.sig) ...")
    src_root = str((BASE_DIR / "src").resolve())
    if src_root not in sys.path:
        sys.path.insert(0, src_root)
    from muse2api.security import INTEGRITY_SIG_FILENAME, build_integrity_manifest

    app_root = DIST_DIR / "app"
    sig_content = build_integrity_manifest(app_root)
    sig_path = app_root / INTEGRITY_SIG_FILENAME
    sig_path.write_text(sig_content + "\n", encoding="utf-8")
    print(f"  [OK] Generated {sig_path.relative_to(DIST_DIR)} ({len(sig_content)} bytes)")
    return sig_path


def write_customer_env_template() -> None:
    print("\n[*] Writing clean customer .env and .env.example (ZERO secrets) ...")
    env_content = """# ==============================================================================
# MuseRouter — Commercial Configuration
# ==============================================================================

# Local server bind
MUSE2API_HOST=127.0.0.1
MUSE2API_PORT=18610

# Upstream browser driver settings
MUSE2API_DRIVER=browser
MUSE2API_WARM_THREADS=0
MUSE2API_MAX_OPEN_TABS=10
MUSE2API_POOL_STRATEGY=round_robin

# Commercial License & OTA Updates
MUSE2API_LICENSE_ENFORCE=true
MUSE2API_LICENSE_URL=https://htmediakey.click
MUSE2API_LICENSE_KEY=

# API keys (leave blank to auto-generate locally on first start)
MUSE2API_API_KEY=
MUSE2API_ADMIN_KEY=
"""
    write_crlf(DIST_DIR / ".env", env_content)
    write_crlf(DIST_DIR / ".env.example", env_content)
    print("  [+] Wrote .env and .env.example")


def bundle_python_portable() -> None:
    print("\n[*] Bundling Python 3.11 Portable + MuseRouter dependencies ...")
    if not PYTHON_EMBEDDED_SRC.is_dir():
        raise FileNotFoundError(f"Python embedded base not found: {PYTHON_EMBEDDED_SRC}")
    if not VENV_SITE_PACKAGES.is_dir():
        raise FileNotFoundError(f"Venv site-packages not found: {VENV_SITE_PACKAGES}")

    py_dst = DIST_DIR / "python"
    py_dst.mkdir(parents=True, exist_ok=True)

    # 1. Copy base Python 3.11 embedded runtime (excluding HTMedia's Lib/site-packages & __pycache__)
    for item in PYTHON_EMBEDDED_SRC.iterdir():
        if item.name in ("__pycache__", "Scripts"):
            continue
        if item.name == "Lib":
            continue
        dst_item = py_dst / item.name
        if item.is_dir():
            shutil.copytree(item, dst_item, dirs_exist_ok=True)
        else:
            shutil.copy2(item, dst_item)

    # 2. Copy MuseRouter runtime dependencies from .venv/Lib/site-packages
    dst_site = py_dst / "Lib" / "site-packages"
    dst_site.mkdir(parents=True, exist_ok=True)

    copied_pkgs = 0
    for item in sorted(VENV_SITE_PACKAGES.iterdir()):
        name = item.name
        lower = name.lower()
        if lower in EXCLUDED_SITE_EXACT:
            continue
        if any(lower.startswith(prefix) for prefix in EXCLUDED_SITE_PREFIXES):
            continue
        dst_item = dst_site / name
        if item.is_dir():
            shutil.copytree(
                item,
                dst_item,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests", "__tests__"),
            )
        else:
            shutil.copy2(item, dst_item)
        copied_pkgs += 1

    # 3. Configure python311._pth so embedded Python always includes ..\app and Lib\site-packages
    pth_content = "python311.zip\n.\n..\n..\\app\nLib\\site-packages\n\nimport site\n"
    write_crlf(py_dst / "python311._pth", pth_content)
    print(f"  [+] Bundled Python 3.11 Portable with {copied_pkgs} site-packages entries.")


def bundle_muse_studio() -> None:
    """Bundle Muse Studio (Infinite Canvas, key-free, port 18620) standalone with ZERO node_modules/."""
    print("\n[*] Bundling Muse Studio (Infinite Canvas, key-free, standalone) ...")

    # 1. Copy native launcher + bat/ps1 launchers
    exe_src = BASE_DIR / "musestudio.exe"
    if not exe_src.is_file():
        raise FileNotFoundError(f"Missing Muse Studio launcher: {exe_src}")
    shutil.copy2(exe_src, DIST_DIR / "musestudio.exe")
    print(f"  [+] Copied musestudio.exe ({exe_src.stat().st_size} bytes)")
    (DIST_DIR / "bin").mkdir(exist_ok=True)
    for tool in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(BASE_DIR / "bin" / tool, DIST_DIR / "bin" / tool)

    for script_name in ("start_studio.bat", "start_studio.ps1"):
        src = BASE_DIR / script_name
        if not src.is_file():
            raise FileNotFoundError(f"Missing {src}")
        write_crlf(DIST_DIR / script_name, src.read_text(encoding="utf-8"))
        print(f"  [+] Copied {script_name} (CRLF)")

    # 2. Copy studio/assets/ (icons)
    assets_src = BASE_DIR / "studio" / "assets"
    if assets_src.is_dir():
        shutil.copytree(assets_src, DIST_DIR / "studio" / "assets", dirs_exist_ok=True)
        print("  [+] Copied studio/assets/")

    templates = BASE_DIR / "studio" / "swarm_templates"
    shipped = DIST_DIR / "studio" / "swarm_templates"
    shipped.mkdir(parents=True, exist_ok=True)
    shutil.copy2(templates / "catalog.json", shipped / "catalog.json")
    pack = "nam-drama-muse-v52"
    shutil.copytree(templates / pack, shipped / pack, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*", "muse-api.json"))

    # 3. Copy Infinite Canvas CLI metadata + built UI assets (ZERO node_modules)
    cli_src = BASE_DIR / "studio" / "infinite_canvas" / "apps" / "cli"
    cli_dst = DIST_DIR / "studio" / "infinite_canvas" / "apps" / "cli"
    (cli_dst / "dist").mkdir(parents=True, exist_ok=True)

    for meta_name in ("package.json", "agent-instructions.md"):
        meta_src = cli_src / meta_name
        if not meta_src.is_file():
            raise FileNotFoundError(f"Missing Muse Studio CLI file: {meta_src}")
        shutil.copy2(meta_src, cli_dst / meta_name)
    print("  [+] Copied studio/infinite_canvas/apps/cli/{package.json, agent-instructions.md}")

    ui_src = cli_src / "dist" / "ui"
    if not ui_src.is_dir() or not (ui_src / "index.html").is_file():
        raise FileNotFoundError(f"Missing built Muse Studio UI: {ui_src}")
    shutil.copytree(ui_src, cli_dst / "dist" / "ui", dirs_exist_ok=True)
    ui_count = sum(1 for p in (cli_dst / "dist" / "ui").rglob("*") if p.is_file())
    print(f"  [+] Copied studio/infinite_canvas/apps/cli/dist/ui/ ({ui_count} files)")

    # 4. Compile standalone ESM bundle dist/index.js with esbuild so ZERO node_modules/ is needed
    node_exe = shutil.which("node")
    if not node_exe:
        raise FileNotFoundError("Node.js (node) not found in PATH; required to bundle Muse Studio.")
    esbuild_main = cli_src / "node_modules" / "esbuild" / "lib" / "main.js"
    if not esbuild_main.is_file():
        raise FileNotFoundError(f"esbuild not found at {esbuild_main}")

    entry_ts = cli_src / "src" / "index.ts"
    outfile_js = cli_dst / "dist" / "index.js"
    bundle_script = (
        f'import {{ build }} from {json.dumps(esbuild_main.as_uri())};\n'
        "await build({\n"
        f"  entryPoints: [{json.dumps(str(entry_ts))}],\n"
        f"  outfile: {json.dumps(str(outfile_js))},\n"
        "  bundle: true,\n"
        "  minify: true,\n"
        '  platform: "node",\n'
        '  target: "node22",\n'
        '  format: "esm",\n'
        "  banner: {\n"
        '    js: \'import { createRequire as __mrCreateRequire } from "node:module"; const require = __mrCreateRequire(import.meta.url);\',\n'
        "  },\n"
        "  plugins: [{\n"
        '    name: "shim-fs-native-extensions",\n'
        "    setup(b) {\n"
        '      b.onResolve({ filter: /^fs-native-extensions$/ }, () => ({ path: "fs-native-extensions", namespace: "shim" }));\n'
        '      b.onLoad({ filter: /.*/, namespace: "shim" }, () => ({\n'
        '        contents: "export function tryLock() { return true; } export function lock() {} export function unlock() {}",\n'
        '        loader: "js",\n'
        "      }));\n"
        "    },\n"
        "  }],\n"
        "});\n"
    )
    with tempfile.TemporaryDirectory(prefix="musestudio_esbuild_") as tmp_dir:
        mjs_path = Path(tmp_dir) / "bundle_studio.mjs"
        mjs_path.write_text(bundle_script, encoding="utf-8")
        res = subprocess.run(
            [node_exe, str(mjs_path)],
            cwd=str(cli_src),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"Muse Studio standalone esbuild failed (exit={res.returncode}):\n"
                f"STDOUT: {res.stdout}\nSTDERR: {res.stderr}"
            )

    bundle_mb = outfile_js.stat().st_size / (1024 * 1024)
    print(f"  [OK] Built standalone Muse Studio bundle: dist/index.js ({bundle_mb:.2f} MB, ZERO node_modules)")


def verify_dist_release() -> None:
    print("\n[*] Verifying dist_release/ security & runtime import ...")

    # 1. Verify ZERO .py files under dist_release/app/
    app_py_files = list((DIST_DIR / "app").rglob("*.py"))
    if app_py_files:
        raise RuntimeError(
            f"SECURITY FAILURE: Found {len(app_py_files)} .py files in dist_release/app/: "
            f"{[str(p.relative_to(DIST_DIR)) for p in app_py_files[:5]]}"
        )
    app_pyc_files = list((DIST_DIR / "app").rglob("*.pyc"))
    if not app_pyc_files:
        raise RuntimeError("BUILD FAILURE: No .pyc files found in dist_release/app/!")
    print(f"  [OK] ZERO .py files in dist_release/app/ ({len(app_pyc_files)} .pyc files verified).")

    # 2. Verify ZERO secrets / data/ / forbidden files in dist_release/
    if (DIST_DIR / "data").exists():
        raise RuntimeError("SECURITY FAILURE: dist_release/data/ must not exist!")
    for path in DIST_DIR.rglob("*"):
        if not path.is_file():
            continue
        rel_posix = path.relative_to(DIST_DIR).as_posix().lower()
        name_lower = path.name.lower()
        if rel_posix.startswith("data/") or "/data/" in rel_posix:
            raise RuntimeError(f"SECURITY FAILURE: Found data file in dist_release/: {rel_posix}")
        if rel_posix.startswith("studio/projects/") or "/studio/projects/" in rel_posix:
            raise RuntimeError(f"SECURITY FAILURE: Found studio/projects file in dist_release/: {rel_posix}")
        if "node_modules/" in rel_posix:
            raise RuntimeError(f"SECURITY FAILURE: Found node_modules file in dist_release/: {rel_posix}")
        if name_lower in FORBIDDEN_FILENAMES or any(
            name_lower.endswith(ext) for ext in FORBIDDEN_EXTENSIONS
        ):
            raise RuntimeError(f"SECURITY FAILURE: Found forbidden file in dist_release/: {rel_posix}")

    # Verify .env has no secret values populated
    env_text = (DIST_DIR / ".env").read_text(encoding="utf-8")
    for line in env_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k_up = k.strip().upper()
        v_clean = v.strip().strip('"').strip("'")
        if k_up in ("MUSE2API_API_KEY", "MUSE2API_ADMIN_KEY", "MUSE2API_LICENSE_KEY", "TUNNEL_TOKEN"):
            if v_clean:
                raise RuntimeError(f"SECURITY FAILURE: .env has non-empty secret for {k_up}!")
    print("  [OK] ZERO secrets, ZERO data/, ZERO forbidden files in dist_release/.")

    # 3. Smoke-test embedded Python import + integrity check with PYTHONPATH=dist_release/app
    sig_file = DIST_DIR / "app" / ".app_integrity.sig"
    if not sig_file.is_file():
        raise RuntimeError("SECURITY FAILURE: Missing dist_release/app/.app_integrity.sig!")

    py_exe = DIST_DIR / "python" / "python.exe"
    env = os.environ.copy()
    env["PYTHONPATH"] = str((DIST_DIR / "app").resolve())
    smoke_code = (
        "from pathlib import Path; "
        "import muse2api.app, muse2api.licensing, muse2api.updater, muse2api.security, uvicorn; "
        "assert muse2api.security.is_protected_build(), 'Expected is_protected_build() == True'; "
        "ok, msg = muse2api.security.verify_code_integrity(Path('app')); "
        "assert ok, f'Integrity check failed: {msg}'; "
        "print('IMPORT_AND_INTEGRITY_OK', muse2api.app.__file__, msg)"
    )
    res = subprocess.run(
        [str(py_exe), "-c", smoke_code],
        cwd=str(DIST_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"RUNTIME IMPORT/INTEGRITY FAILURE (exit={res.returncode}):\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"
        )
    print(f"  [OK] Embedded Python smoke + integrity test passed: {res.stdout.strip()}")

    # 4. Negative tamper test: flip 1 byte in a temp copy of dist_release/app and verify rejection
    with tempfile.TemporaryDirectory(prefix="muserouter_tamper_test_") as tmp_dir:
        tmp_app = Path(tmp_dir) / "app"
        shutil.copytree(DIST_DIR / "app", tmp_app)
        target_pyc = tmp_app / "muse2api" / "licensing.pyc"
        raw = bytearray(target_pyc.read_bytes())
        raw[-1] ^= 0xFF
        target_pyc.write_bytes(bytes(raw))

        tamper_code = (
            "import sys; from pathlib import Path; "
            "import muse2api.security as s; "
            "ok, msg = s.verify_code_integrity(Path(sys.argv[1])); "
            "assert not ok, 'Expected tampered .pyc to fail integrity check!'; "
            "print('TAMPER_CAUGHT_OK:', msg)"
        )
        res_tamper = subprocess.run(
            [str(py_exe), "-c", tamper_code, str(tmp_app)],
            cwd=str(DIST_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if res_tamper.returncode != 0:
            raise RuntimeError(
                f"TAMPER DETECTION TEST FAILED (exit={res_tamper.returncode}):\n"
                f"STDOUT: {res_tamper.stdout}\nSTDERR: {res_tamper.stderr}"
            )
        print(f"  [OK] Embedded Python tamper test passed: {res_tamper.stdout.strip()}")

    # 5. Verify Muse Studio bundled files + standalone smoke test (ZERO node_modules, ZERO license check)
    required_studio_files = [
        "musestudio.exe",
        "start_studio.bat",
        "start_studio.ps1",
        "studio/infinite_canvas/apps/cli/package.json",
        "studio/infinite_canvas/apps/cli/agent-instructions.md",
        "studio/infinite_canvas/apps/cli/dist/index.js",
        "studio/infinite_canvas/apps/cli/dist/ui/index.html",
        "studio/swarm_templates/nam-drama-muse-v52/02_Cong_Cu_Va_Scripts/variety_ledger_tool.py",
    ]
    for rel_item in required_studio_files:
        if not (DIST_DIR / rel_item).is_file():
            raise RuntimeError(f"BUILD FAILURE: Missing Muse Studio file in dist_release/: {rel_item}")

    node_exe = shutil.which("node")
    if node_exe:
        studio_entry = DIST_DIR / "studio" / "infinite_canvas" / "apps" / "cli" / "dist" / "index.js"
        test_port = 18629
        with tempfile.TemporaryDirectory(prefix="musestudio_smoke_") as tmp_data:
            proc = subprocess.Popen(
                [node_exe, str(studio_entry), "serve", "--port", str(test_port), "--data-dir", tmp_data],
                cwd=str(DIST_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                healthy = False
                health_body = ""
                for _ in range(25):
                    if proc.poll() is not None:
                        out_b, err_b = proc.communicate(timeout=5)
                        raise RuntimeError(
                            f"MUSE STUDIO SMOKE FAILURE (exit={proc.returncode}):\n"
                            f"STDOUT: {out_b.decode('utf-8', 'replace')}\n"
                            f"STDERR: {err_b.decode('utf-8', 'replace')}"
                        )
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{test_port}/health", timeout=2) as resp:
                            if resp.status == 200:
                                health_body = resp.read().decode("utf-8", "replace").strip()
                                healthy = True
                                break
                    except Exception:
                        time.sleep(0.3)
                if not healthy:
                    raise RuntimeError("MUSE STUDIO SMOKE FAILURE: /health did not return 200 within timeout!")
                print(f"  [OK] Muse Studio standalone smoke test passed: {health_body}")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()


def build_ota_patch(vinfo: dict[str, str]) -> Path:
    print("\n[*] Building cumulative OTA patch zip ...")
    UPDATES_OUT_DIR.mkdir(parents=True, exist_ok=True)
    version = vinfo["version"]
    patch_filename = f"muserouter_patch_v{version}.zip"
    patch_path = UPDATES_OUT_DIR / patch_filename

    if patch_path.exists():
        patch_path.unlink()

    included = 0
    with zipfile.ZipFile(patch_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        # 1. app/muse2api/** (all .pyc + web/)
        app_pkg = DIST_DIR / "app" / "muse2api"
        for f in sorted(app_pkg.rglob("*")):
            if not f.is_file():
                continue
            if f.suffix.lower() == ".py":
                raise RuntimeError(f"SECURITY FAILURE: Refusing to pack .py into OTA: {f}")
            arcname = f.relative_to(DIST_DIR).as_posix()
            zf.write(f, arcname)
            included += 1

        # 1b. app/.app_integrity.sig
        sig_src = DIST_DIR / "app" / ".app_integrity.sig"
        if not sig_src.is_file():
            raise RuntimeError("SECURITY FAILURE: Missing app/.app_integrity.sig for OTA patch!")
        zf.write(sig_src, "app/.app_integrity.sig")
        included += 1

        # 2. version.json and start_muserouter.bat (NEVER .env or data/)
        for root_file in ("version.json", "start_muserouter.bat"):
            src_f = DIST_DIR / root_file
            zf.write(src_f, root_file)
            included += 1

    # Verify OTA zip integrity & security
    with zipfile.ZipFile(patch_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"OTA zip corrupt member: {bad}")
        if "app/.app_integrity.sig" not in zf.namelist():
            raise RuntimeError("SECURITY FAILURE: app/.app_integrity.sig missing from OTA zip!")
        for name in zf.namelist():
            norm = name.replace("\\", "/").lstrip("./")
            low = norm.lower()
            base = low.rsplit("/", 1)[-1]
            if low.endswith(".py"):
                raise RuntimeError(f"SECURITY FAILURE: .py found in OTA zip: {norm}")
            if base in (".env", ".env.example") or base in FORBIDDEN_FILENAMES:
                raise RuntimeError(f"SECURITY FAILURE: Forbidden file in OTA zip: {norm}")
            if low.startswith(("data/", "python/", "backup_versions/")):
                raise RuntimeError(f"SECURITY FAILURE: Forbidden dir in OTA zip: {norm}")

    size_mb = round(patch_path.stat().st_size / (1024 * 1024), 2)
    update_manifest = {
        "latest_version": version,
        "release_date": vinfo["updated_at"],
        "changelog": vinfo["changelog"],
        "min_version_required": version,
        "download_filename": patch_filename,
        "size_mb": size_mb,
    }
    manifest_path = UPDATES_OUT_DIR / "version.json"
    manifest_path.write_text(
        json.dumps(update_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"  [OK] Built OTA patch: {patch_path} ({included} files, {size_mb:.2f} MB)")
    print(f"  [OK] Wrote OTA manifest: {manifest_path}")
    return patch_path


def find_iscc() -> Path:
    for cand in ISCC_CANDIDATES:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        f"Inno Setup 6 ISCC.exe not found in: {[str(c) for c in ISCC_CANDIDATES]}"
    )


def build_inno_installer(vinfo: dict[str, str]) -> Path:
    print("\n[*] Compiling 1-Click Installer via Inno Setup 6 (ISCC.exe) ...")
    iscc = find_iscc()
    iss_file = BASE_DIR / "build_installer.iss"
    if not iss_file.is_file():
        raise FileNotFoundError(f"Missing {iss_file}")

    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(iscc),
        f"/DMyAppVersion={vinfo['version']}",
        f"/DSourceDir={DIST_DIR.resolve()}",
        f"/DOutputDir={RELEASE_DIR.resolve()}",
        str(iss_file),
    ]
    print(f"  [*] Running: {iscc} {iss_file.name}")
    res = subprocess.run(
        cmd,
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"Inno Setup compilation failed (exit={res.returncode}):\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )

    setup_exe = RELEASE_DIR / "MuseRouter_Setup.exe"
    if not setup_exe.is_file():
        raise FileNotFoundError(f"Expected installer not produced: {setup_exe}")

    size_mb = setup_exe.stat().st_size / (1024 * 1024)
    if size_mb <= 10.0:
        raise RuntimeError(
            f"Installer size ({size_mb:.2f} MB) is unexpectedly small (expected > 10 MB)!"
        )

    # Copy to Desktop and D:\htmedia-key-dev\updates\muserouter\
    DESKTOP_DIR.mkdir(parents=True, exist_ok=True)
    desktop_dst = DESKTOP_DIR / "MuseRouter_Setup.exe"
    shutil.copy2(setup_exe, desktop_dst)

    UPDATES_OUT_DIR.mkdir(parents=True, exist_ok=True)
    updates_dst = UPDATES_OUT_DIR / "MuseRouter_Setup.exe"
    shutil.copy2(setup_exe, updates_dst)

    sha256 = hashlib.sha256(setup_exe.read_bytes()).hexdigest()
    print(f"  [OK] Compiled installer: {setup_exe} ({size_mb:.2f} MB, SHA256={sha256[:16]}...)")
    print(f"  [OK] Copied to Desktop : {desktop_dst}")
    print(f"  [OK] Copied to Updates : {updates_dst}")
    return setup_exe


def main() -> None:
    print("=" * 78)
    print("  MUSEROUTER — COMMERCIAL PROTECTED RELEASE & 1-CLICK INSTALLER BUILDER")
    print("=" * 78)
    vinfo = load_version_info()
    print(f"[*] Target version: v{vinfo['version']} ({vinfo['updated_at']})")

    clean_dist_dir()
    compile_muse2api_package()
    copy_web_and_assets()
    generate_integrity_signature()
    write_customer_env_template()
    bundle_python_portable()
    bundle_muse_studio()
    verify_dist_release()
    patch_zip = build_ota_patch(vinfo)
    setup_exe = build_inno_installer(vinfo)

    print("\n" + "=" * 78)
    print("  BUILD COMPLETED SUCCESSFULLY!")
    print(f"  - Dist dir   : {DIST_DIR}")
    print(f"  - OTA patch  : {patch_zip} ({patch_zip.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"  - Installer  : {setup_exe} ({setup_exe.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"  - Desktop    : {DESKTOP_DIR / 'MuseRouter_Setup.exe'}")
    print(f"  - Gateway    : {UPDATES_OUT_DIR / 'MuseRouter_Setup.exe'}")
    print("=" * 78)


if __name__ == "__main__":
    main()
