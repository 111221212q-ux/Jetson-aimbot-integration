"""Read and set Jetson fan profiles through the existing system services."""

from pathlib import Path
import re
import subprocess
import sys
import time


CONFIG = Path('/etc/nvfancontrol.conf')
HWMON = Path('/sys/class/hwmon')
MODES = ('quiet', 'cool', 'full')
FAN_NAME = 'pwmfan'


def available_profiles(config=CONFIG):
    try:
        defined = set(re.findall(r'^\s*FAN_PROFILE\s+(\w+)\s*\{', config.read_text(), re.MULTILINE))
    except OSError:
        return []
    return [mode for mode in MODES if mode in defined]


def fan_state(command):
    profiles = available_profiles()
    result = {'profiles': profiles, 'profile': None, 'rpm': None}
    if not profiles:
        return result
    try:
        command(['systemctl', 'is-active', 'nvfancontrol.service'], timeout=2)
        status = command(['/usr/sbin/nvfancontrol', '-q'], timeout=2)
        current = re.search(r'^FAN1:FAN_PROFILE:(\w+)\s*$', status, re.MULTILINE)
        if current:
            result['profile'] = current[1]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    for path in HWMON.glob('hwmon*/rpm'):
        try:
            if (path.parent / 'name').read_text().strip() == 'pwm_tach':
                result['rpm'] = int(path.read_text())
                break
        except (OSError, ValueError):
            continue
    return result


def set_profile(mode):
    if mode not in available_profiles():
        raise ValueError('设备没有此风扇模式')
    from jtop import jtop

    # jtop also saves its preference, so its service cannot undo this at boot.
    with jtop(interval=0.5) as jetson:
        if mode not in jetson.fan.all_profiles(FAN_NAME) or not jetson.ok():
            raise ValueError('jtop 无法控制此风扇')
        previous = jetson.fan.get_profile(FAN_NAME)
        if previous == mode:
            return
        jetson.fan.set_profile(FAN_NAME, mode)
        if wait_for_profile(jetson, mode):
            return
        if previous in MODES:
            jetson.fan.set_profile(FAN_NAME, previous)
            if wait_for_profile(jetson, previous):
                raise ValueError('切换超时，已恢复原风扇模式')
        raise ValueError('风扇模式未确认，请查看设备状态')


def wait_for_profile(jetson, mode):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline and jetson.ok():
        if jetson.fan.get_profile(FAN_NAME) == mode:
            return True
    return False


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('需要一个风扇模式')
        set_profile(sys.argv[1])
    except Exception as error:
        sys.exit(str(error))
