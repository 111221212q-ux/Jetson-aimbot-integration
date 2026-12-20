"""Build a self-contained, zero-dependency Windows portable PC client bundle.

The output zip contains a relocatable Python runtime (with Tk for the status
panel), numpy, zstandard, optional isal, the prebuilt native SSSE3
filter/packing DLL, the PC capture/status scripts, and double-click launchers.
"""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = (
    'pc_capture.py',
    'pc_dxgi.py',
    'pc_codec.py',
    'pc_geometry.py',
    'pc_protocol.py',
    'pc_resize.py',
    'pc_visual_radar.py',
    'pc_doctor.py',
    'pc_client.ps1',
    'pc_sender.ps1',
    'requirements-pc.txt',
)
SITE_PACKAGES = ('numpy', 'numpy.libs', 'zstandard', 'isal')
STDLIB_EXCLUDES = {
    '__pycache__', 'ensurepip', 'idlelib', 'lib2to3', 'site-packages',
    'test', 'turtledemo', 'venv',
}
TCL_EXCLUDES = {'tzdata', 'msgs', 'demos', 'images'}


def find_base_python(venv_dir: Path) -> Path:
    cfg = venv_dir / 'pyvenv.cfg'
    if cfg.is_file():
        for line in cfg.read_text(encoding='utf-8', errors='replace').splitlines():
            if line.lower().startswith('home'):
                home = Path(line.split('=', 1)[1].strip())
                if (home / 'python.exe').is_file():
                    return home
    base = Path(sys.base_prefix)
    if (base / 'python.exe').is_file():
        return base
    raise RuntimeError('Cannot locate base Python installation with python.exe')


def ensure_filter_dll(output_dll: Path) -> Path:
    gpp = shutil.which('g++')
    src_filter = ROOT / 'src' / 'io' / 'pc_filter.cpp'
    src_dll = ROOT / 'scripts' / 'test' / 'pc_filter_dll.cpp'
    if gpp and src_filter.is_file() and src_dll.is_file():
        output_dll.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            gpp, '-O3', '-std=c++17', '-shared', '-static-libgcc', '-static-libstdc++',
            f'-I{ROOT / "src"}', str(src_dll), str(src_filter), '-o', str(output_dll),
        ]
        subprocess.run(cmd, check=True)
        return output_dll
    for fallback in (
        ROOT / 'build' / 'pc-input' / 'pc_filter-build.dll',
        ROOT / 'build' / 'pc-input' / 'pc_filter.dll',
    ):
        if fallback.is_file():
            output_dll.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fallback, output_dll)
            return output_dll
    raise RuntimeError('No prebuilt pc_filter.dll or g++ compiler found')


def copy_filtered_tree(src: Path, dst: Path, exclude_dirs: set[str], skip_tests: bool = False):
    for path in src.rglob('*'):
        rel = path.relative_to(src)
        parts = set(rel.parts)
        if parts & exclude_dirs:
            continue
        if skip_tests and ('tests' in parts or 'testing' in parts):
            continue
        if path.suffix in ('.pyc', '.pyo', '.pdb', '.lib', '.a'):
            continue
        target = dst / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def write_launchers(stage: Path):
    launchers = {
        '1-临时启动.bat': (
            '@echo off\r\n'
            'chcp 65001 >nul\r\n'
            'title 显示串流客户端\r\n'
            'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\\pc_client.ps1" -Action Run -WithRadar\r\n'
            'pause\r\n'
        ),
        '2-安装开机自启.bat': (
            '@echo off\r\n'
            'chcp 65001 >nul\r\n'
            'title 安装显示串流客户端自启\r\n'
            'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\\pc_client.ps1" -Action Install -WithRadar\r\n'
            'pause\r\n'
        ),
        '3-连接诊断.bat': (
            '@echo off\r\n'
            'chcp 65001 >nul\r\n'
            'title 连接诊断\r\n'
            'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\\pc_client.ps1" -Action Doctor\r\n'
            'pause\r\n'
        ),
        '4-打开Nano控制台.bat': (
            '@echo off\r\n'
            'start "" "http://192.168.55.1:8765/"\r\n'
        ),
        '5-卸载开机自启.bat': (
            '@echo off\r\n'
            'chcp 65001 >nul\r\n'
            'title 卸载显示串流客户端自启\r\n'
            'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\\pc_client.ps1" -Action Uninstall\r\n'
            'pause\r\n'
        ),
        '使用说明.txt': (
            '显示串流客户端（Windows 电脑端）\r\n'
            '================================\r\n\r\n'
            '本压缩包已内置独立 Python 运行时、原生 SSSE3 加速库与状态面板组件，\r\n'
            '新电脑无需安装 Python、Git、MinGW，也无需联网。\r\n\r\n'
            '快速开始：\r\n'
            '1. 给 Nano 接上独立电源，再用 USB 数据线连接到这台 Windows 电脑。\r\n'
            '2. 鼠标即可直接使用；打开浏览器访问 http://192.168.55.1:8765/（或双击 4-打开Nano控制台.bat）。\r\n'
            '3. 如果这台电脑的屏幕不是 2560×1440（例如 1920×1080 或 3840×2160），\r\n'
            '   在控制台「识别与瞄点 → 电脑桌面分辨率」中选对应分辨率，点击「保存并应用」。\r\n'
            '4. 运行方式二选一：\r\n'
            '   - 临时使用：直接双击 1-临时启动.bat（不写系统计划任务，关闭窗口即退出）。\r\n'
            '   - 长期使用：解压到固定英文目录（如 C:\\DisplayLink）后双击 2-安装开机自启.bat，\r\n'
            '     以后插上 USB 即可自动抓屏与显示状态面板。\r\n'
            '5. 若连不上或无画面，双击 3-连接诊断.bat 查看具体原因。\r\n'
        ),
    }
    for name, content in launchers.items():
        (stage / name).write_bytes(content.encode('utf-8'))


def build_bundle(output_zip: Path, venv_dir: Path):
    base_python = find_base_python(venv_dir)
    site_src = venv_dir / 'Lib' / 'site-packages'
    if not site_src.is_dir():
        raise RuntimeError(f'Missing site-packages directory: {site_src}')

    stage = output_zip.parent / 'stage'
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)

    py_dst = stage / 'python'
    py_dst.mkdir(parents=True, exist_ok=True)
    for filename in ('python.exe', 'pythonw.exe', 'python3.dll', 'python310.dll',
                     'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'):
        src_file = base_python / filename
        if src_file.is_file():
            shutil.copy2(src_file, py_dst / filename)

    copy_filtered_tree(base_python / 'DLLs', py_dst / 'DLLs', {'__pycache__'})
    copy_filtered_tree(base_python / 'Lib', py_dst / 'Lib', STDLIB_EXCLUDES, skip_tests=True)

    tcl_src = base_python / 'tcl'
    for sub in ('tcl8.6', 'tk8.6'):
        if (tcl_src / sub).is_dir():
            copy_filtered_tree(tcl_src / sub, py_dst / 'tcl' / sub, TCL_EXCLUDES)

    pkg_dst = py_dst / 'Lib' / 'site-packages'
    pkg_dst.mkdir(parents=True, exist_ok=True)
    for pkg in SITE_PACKAGES:
        src_pkg = site_src / pkg
        if not src_pkg.is_dir():
            if pkg in ('numpy', 'zstandard'):
                raise RuntimeError(f'Required package missing from {site_src}: {pkg}')
            continue
        copy_filtered_tree(src_pkg, pkg_dst / pkg, {'__pycache__', 'include', 'doc'}, skip_tests=True)

    scripts_dst = stage / 'scripts'
    scripts_dst.mkdir(parents=True, exist_ok=True)
    for name in CLIENT_SCRIPTS:
        shutil.copy2(ROOT / 'scripts' / name, scripts_dst / name)

    ensure_filter_dll(stage / 'build' / 'pc-input' / 'pc_filter.dll')
    write_launchers(stage)

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = output_zip.with_suffix('.zip.tmp')
    root_folder = 'display-link'
    with zipfile.ZipFile(tmp_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(stage.rglob('*')):
            if file_path.is_file():
                arcname = f'{root_folder}/{file_path.relative_to(stage).as_posix()}'
                zf.write(file_path, arcname)
    tmp_zip.replace(output_zip)

    sha256 = hashlib.sha256(output_zip.read_bytes()).hexdigest()
    raw_bytes = sum(p.stat().st_size for p in stage.rglob('*') if p.is_file())
    zip_bytes = output_zip.stat().st_size
    print(f'Built: {output_zip}')
    print(f'Uncompressed: {raw_bytes / 1048576:.1f} MB | Zip: {zip_bytes / 1048576:.1f} MB | SHA256: {sha256}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--venv', type=Path, default=ROOT / 'build' / 'tools' / 'pc-capture-venv')
    parser.add_argument('--output', type=Path, default=ROOT / 'build' / 'pc-portable' / 'display-link.zip')
    args = parser.parse_args()
    build_bundle(args.output.resolve(), args.venv.resolve())


if __name__ == '__main__':
    main()
