"""Change composite USB identity with an independent timed rollback.

This changes descriptors only. Vendor feature-report forwarding is separate.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
GADGET=Path('/sys/kernel/config/usb_gadget/l4t')
DATA=ROOT/'build/usb-identity'
UNIT='jetson-aimbot-passthrough.service'
FIELDS=('idVendor','idProduct','strings/0x409/manufacturer','strings/0x409/product')


def run(args,check=True):
    return subprocess.run(args,check=check,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)


def snapshot():
    state={field:(GADGET/field).read_text().strip() for field in FIELDS}
    state['udc']=(GADGET/'UDC').read_text().strip()
    pid=run(['systemctl','show',UNIT,'-p','MainPID','--value']).stdout.strip()
    argv=[]
    if pid and pid!='0':argv=(Path('/proc')/pid/'cmdline').read_bytes().decode().strip('\0').split('\0')
    if argv and Path(argv[0])!=ROOT/'bin/aimbot':raise ValueError('Unexpected active program')
    state['argv']=argv
    return state


def start(argv):
    if not argv:return
    run(['systemctl','stop',UNIT],check=False)
    run(['systemd-run','--unit='+UNIT.removesuffix('.service'),'--collect','--property=Type=exec',
         '--property=Restart=always','--property=RestartSec=1','--working-directory='+str(ROOT),
         '/usr/bin/stdbuf','-oL','-eL',*argv])


def write_identity(values,udc):
    (GADGET/'UDC').write_text('\n')
    try:
        for field in FIELDS:(GADGET/field).write_text(values[field]+'\n')
    finally:
        (GADGET/'UDC').write_text(udc+'\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('apply','watchdog','confirm','restore','boot'))
    args=parser.parse_args()
    if os.geteuid()!=0:raise SystemExit('Root required')
    DATA.mkdir(parents=True,exist_ok=True)
    if args.action=='boot':
        values=dict(zip(FIELDS,('0x1532','0x0099','Razer','Razer Basilisk V3')))
        if all((GADGET/field).read_text().strip()==value for field,value in values.items()):return
        active=run(['systemctl','show',UNIT,'-p','MainPID','--value']).stdout.strip()
        if active not in ('','0'):raise ValueError('Boot identity must run before the mouse process')
        udc=(GADGET/'UDC').read_text().strip()
        if not udc:raise ValueError('No bound gadget to configure')
        write_identity(values,udc)
        return
    if args.action=='confirm':
        if (GADGET/'idVendor').read_text().strip()!='0x1532' or (GADGET/'idProduct').read_text().strip()!='0x0099':
            raise ValueError('Expected Razer identity is not active')
        (DATA/'confirmed').write_text(str(time.time()))
        print('Identity confirmed; rollback timer released')
        return
    if args.action=='watchdog':
        for _ in range(180):
            if (DATA/'confirmed').exists():return
            time.sleep(1)
        old=json.loads((DATA/'original.json').read_text())
        run(['systemctl','stop',UNIT],check=False)
        write_identity(old,old['udc']);start(old['argv'])
        print('No confirmation received: restored original USB identity',flush=True)
        return
    if args.action=='restore':
        run(['systemctl','disable','jetson-usb-identity.service'],check=False)
        old=json.loads((DATA/'original.json').read_text())
        run(['systemctl','stop',UNIT],check=False)
        write_identity(old,old['udc']);start(old['argv'])
        print('Original identity restored')
        return
    time.sleep(2)  # Return the systemd dispatch result before USB disconnects.
    old=snapshot()
    if not old['udc']:raise ValueError('UDC is not bound')
    if (DATA/'original.json').exists():raise ValueError('Backup already exists; inspect before retrying')
    (DATA/'original.json').write_text(json.dumps(old,indent=2))
    os.chmod(DATA/'original.json',0o600)
    run(['systemd-run','--unit=nano-usb-identity-recovery','--collect','--property=RuntimeMaxSec=240',
         '/usr/bin/python3',str(Path(__file__).resolve()),'watchdog'])
    run(['systemctl','stop',UNIT],check=False)
    values=dict(zip(FIELDS,('0x1532','0x0099','Razer','Razer Basilisk V3')))
    try:
        write_identity(values,old['udc']);start(old['argv'])
        print('Razer identity applied; waiting for host verification',flush=True)
    except Exception:
        write_identity(old,old['udc']);start(old['argv'])
        raise


if __name__=='__main__':main()
