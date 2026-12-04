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

# Identities this tool can write. `factory` keeps the identity the L4T image
# ships, which is the one a host sees from a plain development board and the
# only one whose interfaces and product claim agree. A vendor identity is a
# claim about a specific product: when the interface layout cannot match that
# product, the claim is more visible than no claim at all, because the host
# binds vendor drivers that then fail on the interfaces they do not recognise.
IDENTITIES={
    'factory': None,
    'razer': {'idVendor':'0x1532','idProduct':'0x0099',
              'strings/0x409/manufacturer':'Razer','strings/0x409/product':'Razer Basilisk V3'},
}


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
    parser.add_argument('--identity',choices=sorted(IDENTITIES),default='factory',
                        help='identity apply writes; factory keeps the image default')
    args=parser.parse_args()
    if os.geteuid()!=0:raise SystemExit('Root required')
    DATA.mkdir(parents=True,exist_ok=True)
    if args.action=='boot':
        # Boot restores the image identity instead of overwriting it. A host that
        # has seen this unit before keeps one stable device entry, and no unit
        # advertises a product whose interfaces it does not implement.
        if not (DATA/'original.json').exists():return
        old=json.loads((DATA/'original.json').read_text())
        if all((GADGET/field).read_text().strip()==old[field] for field in FIELDS):return
        active=run(['systemctl','show',UNIT,'-p','MainPID','--value']).stdout.strip()
        if active not in ('','0'):raise ValueError('Boot identity must run before the mouse process')
        udc=(GADGET/'UDC').read_text().strip()
        if not udc:raise ValueError('No bound gadget to configure')
        write_identity(old,udc)
        return
    if args.action=='confirm':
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
    values=IDENTITIES[args.identity] or old
    try:
        write_identity(values,old['udc']);start(old['argv'])
        print(f'{args.identity} identity applied; waiting for host verification',flush=True)
    except Exception:
        write_identity(old,old['udc']);start(old['argv'])
        raise


if __name__=='__main__':main()
