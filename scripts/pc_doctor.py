"""Diagnose Windows-to-Nano USB link, display geometry, and capture readiness."""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
import socket
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))


def check_dependencies():
    results = {}
    for module in ('numpy', 'zstandard', 'isal', 'tkinter'):
        results[module] = importlib.util.find_spec(module) is not None
    dll_path = ROOT / 'build' / 'pc-input' / 'pc_filter.dll'
    dll_state = 'missing'
    if dll_path.is_file():
        try:
            import ctypes
            dll = ctypes.CDLL(str(dll_path))
            has_encode = hasattr(dll, 'encode_size') or hasattr(dll, 'encode')
            has_pack = hasattr(dll, 'bgra_to_bgr')
            dll_state = 'encode+pack' if (has_encode and has_pack) else ('encode-only' if has_encode else 'loaded')
        except OSError as exc:
            dll_state = f'error: {exc}'
    results['pc_filter_dll'] = dll_state
    return results


def fetch_nano_state(host, port=8765, timeout=2.5):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f'http://{host}:{port}/api/state'
    with opener.open(url, timeout=timeout) as reply:
        return json.load(reply)


def check_tcp(host, port, timeout=1.5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def local_ipv4_addresses():
    addrs = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass
    return addrs


def detect_outputs():
    try:
        import pc_dxgi
        return pc_dxgi.list_outputs(), None
    except Exception as exc:
        return [], str(exc)


def read_sender_status(status_path=None):
    path = Path(status_path) if status_path else (ROOT / 'build' / 'pc-input' / 'sender-status.json')
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='192.168.55.1')
    parser.add_argument('--console-port', type=int, default=8765)
    parser.add_argument('--brief', action='store_true')
    parser.add_argument('--status-file', type=Path, default=None)
    args = parser.parse_args()

    ok = True
    print(f'=== Jetson PC Client Diagnostics ({args.host}) ===')

    deps = check_dependencies()
    missing_core = [k for k in ('numpy', 'zstandard') if not deps[k]]
    if missing_core:
        ok = False
        print(f'[FAIL] 缺少运行依赖: {", ".join(missing_core)}')
    else:
        print(
            f"[OK]   运行依赖就绪 (numpy, zstandard, isal={'yes' if deps['isal'] else 'fallback'}, "
            f"tkinter={'yes' if deps['tkinter'] else 'no'}, pc_filter.dll={deps['pc_filter_dll']})"
        )

    outputs, out_err = detect_outputs()
    if out_err:
        print(f'[WARN] 无法枚举显示器: {out_err}')
    else:
        parts = []
        for o in outputs:
            if not o['attached']:
                continue
            rot = '' if o['rotation'] == 1 else f"(rot={o['rotation']})"
            parts.append(f"#{o['index']}:{o['width']}x{o['height']}{rot}")
        desc = ', '.join(parts) or '无'
        print(f'[INFO] 本机显示器: {desc}')

    state = None
    try:
        state = fetch_nano_state(args.host, args.console_port)
    except Exception as exc:
        ok = False
        print(f'[FAIL] 无法连接 Nano 控制台 http://{args.host}:{args.console_port}/ ({exc})')
        ips = local_ipv4_addresses()
        if any(ip.startswith('192.168.55.') for ip in ips):
            print('       检测到 192.168.55.x 网卡，但 8765 端口未响应；请检查 Nano 供电或控制台服务。')
        elif any(ip.startswith('169.254.') for ip in ips):
            print('       检测到 169.254.x.x 自动私有地址，USB 网卡未获取到 Nano DHCP；请重新插拔数据线或重启 Nano。')
        else:
            print('       未检测到 192.168.55.x USB 网卡；请确认 Nano 已接独立电源且 USB 数据线接入主机。')
        return 1

    service = state.get('service', {})
    pipeline = state.get('pipeline') or {}
    game = service.get('game')
    running = service.get('running', False)
    geom = service.get('pc_geometry')
    desktop = service.get('pc_desktop')
    if not desktop and game:
        profile = next((g.get('profile') for g in state.get('games', []) if g.get('id') == game), None) or {}
        pc = profile.get('capture', {}).get('pc', {})
        desktop = [pc.get('desktop_width', 2560), pc.get('desktop_height', 1440)]

    print(
        f"[OK]   Nano 已连接 · 游戏={game or '未运行'} · 服务={'运行中' if running else '已停止'} "
        f"· 辅助={'开' if service.get('assistance') else '关'}"
    )

    if geom:
        dw, dh = (desktop or [2560, 1440])[:2]
        print(
            f"[INFO] 电脑抓屏模式: {geom[1]}→{geom[0]} · 期望桌面 {dw}×{dh} · "
            f"串流={'已连接' if pipeline.get('connected') else '待连接'} · "
            f"FPS={pipeline.get('input_fps', 0):.0f}/{pipeline.get('inference_fps', 0):.0f}"
        )
        matched = any(
            o['attached'] and o['rotation'] == 1 and (o['width'], o['height']) == (dw, dh)
            for o in outputs
        )
        if outputs and not matched:
            ok = False
            print(
                f'[WARN] 本机屏幕分辨率与 Nano 期望 ({dw}×{dh}) 不一致！'
                f'请打开 http://{args.host}:{args.console_port}/ 切换「电脑桌面分辨率」并点击「保存并应用」。'
            )
        elif outputs:
            print(f'[OK]   本机显示器与 Nano 期望分辨率 ({dw}×{dh}) 匹配')
    else:
        print('[INFO] 当前游戏使用 USB 采集卡或未启动 PC 抓屏')

    if not args.brief:
        status = read_sender_status(args.status_file)
        if status:
            print(
                f"[INFO] 发送端状态: state={status.get('state')} · slot={status.get('game')} · "
                f"sent={status.get('sent', 0)} · errors={len(status.get('recent_errors') or [])}"
            )
            for err in (status.get('recent_errors') or [])[-3:]:
                print(f'       recent_error: {err}')
        else:
            print('[INFO] 尚未生成 sender-status.json（发送端未运行或首次启动）')

        if sys.platform == 'win32':
            for task in ('DisplayStream', 'DisplayStatus'):
                proc = subprocess.run(
                    ['schtasks', '/Query', '/TN', task, '/FO', 'LIST'],
                    capture_output=True, text=True, timeout=5
                )
                state_line = next((l.split(':', 1)[1].strip() for l in proc.stdout.splitlines() if ':' in l and ('Status' in l or '状态' in l)), None)
                print(f"[INFO] 计划任务 {task}: {state_line if proc.returncode == 0 else '未安装'}")

    print('=== 诊断完成 ===')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
