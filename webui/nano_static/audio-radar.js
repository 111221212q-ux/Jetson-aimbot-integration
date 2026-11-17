'use strict';

const ui = (id) => document.getElementById('radar-' + id);
const gameNames = {
    'delta-force': '三角洲行动', cs2: 'CS2', apex: 'APEX',
    valorant: '无畏契约', manual: '手动选择的进程',
};
const statusLabels = {
    offline: '等待 Windows 采集器',
    unavailable: 'Nano 接收端未启动',
    idle: '等待游戏启动',
    error: 'Windows 音频采集失败',
    unreachable: '与 Nano 连接中断',
};
const floorDb = -90;
const defaultThresholdDb = -50;
const centerDb = 1;  // Ignore channel differences smaller than 1 dB for the label.
const refreshMs = 100;  // Keep the USB console display at 10 updates per second.
const storageKey = 'nano-audio-radar-threshold';

function threshold() {
    const value = ui('threshold').valueAsNumber;
    return Number.isFinite(value) ? Math.max(floorDb, Math.min(0, value)) : defaultThresholdDb;
}

try {
    const stored = localStorage.getItem(storageKey);
    if (stored !== null) ui('threshold').value = stored;
} catch {}
ui('threshold').addEventListener('change', () => {
    ui('threshold').value = threshold();
    try { localStorage.setItem(storageKey, ui('threshold').value); } catch {}
});

function render(state) {
    const active = state.status === 'live';
    const left = active ? state.left_db : floorDb;
    const right = active ? state.right_db : floorDb;
    const top = Math.max(left, right);
    const gate = threshold();
    const audible = active && top > floorDb && top >= gate;
    ui('source').textContent = active ? gameNames[state.game] : 'Windows 游戏音频';
    ui('status').textContent = active ? '采集中' : (statusLabels[state.status] ?? '未知状态');
    ui('left').value = left;
    ui('right').value = right;
    ui('left-db').textContent = active ? left.toFixed(1) + ' dBFS' : '—';
    ui('right-db').textContent = active ? right.toFixed(1) + ' dBFS' : '—';
    const marker = ui('marker');
    marker.setAttribute('visibility', audible ? 'visible' : 'hidden');
    if (!audible) {
        ui('direction').textContent = active ? '未达到显示门限' : '—';
        return;
    }
    const leftAmplitude = 10 ** (left / 20);
    const rightAmplitude = 10 ** (right / 20);
    const pan = (rightAmplitude - leftAmplitude) / (rightAmplitude + leftAmplitude);
    const angle = pan * Math.PI / 2;
    const strength = Math.max(0.1, (top - gate) / Math.max(1, -gate));
    marker.setAttribute('cx', 160 + 125 * strength * Math.sin(angle));
    marker.setAttribute('cy', 125 - 104 * strength * Math.cos(angle));
    ui('direction').textContent = Math.abs(left - right) < centerDb ? '左右接近'
        : left > right ? '偏左' : '偏右';
}

async function refresh() {
    try {
        if (!document.hidden) {
            const response = await fetch('/api/audio-radar', {signal: AbortSignal.timeout(1000)});
            if (!response.ok) throw Error('Audio radar request failed');
            render(await response.json());
        }
    } catch {
        render({status: 'unreachable'});
    } finally {
        setTimeout(refresh, refreshMs);
    }
}
refresh();
