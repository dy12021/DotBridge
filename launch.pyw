"""User-logon and desktop launcher for the existing authenticated DotBridge services."""
import msvcrt
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent
RUNTIME=ROOT/'runtime'
RUNTIME.mkdir(exist_ok=True)

def main():
    startup='--startup' in sys.argv
    if startup:time.sleep(12)
    py=Path(sys.executable).with_name('python.exe')
    args=[str(py),'-X','utf8',str(ROOT/'start.py')]
    if (RUNTIME/'tunnel.dpapi').is_file():args.append('--connected')
    if startup:args.append('--headless')
    # Serialize launch attempts; the OS releases the lock even after a crash.
    with (RUNTIME/'launcher.lock').open('a+b') as lock, (RUNTIME/'launcher.log').open('a',encoding='utf8') as log:
        lock.seek(0)
        for _ in range(60):
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                break
            except OSError:time.sleep(0.5)
        else:
            log.write(time.strftime('%Y-%m-%d %H:%M:%S')+' launcher busy; no duplicate launch\n');return 1
        try:
            for delay in ((0,10,30) if startup else (0,)):
                if delay:time.sleep(delay)
                result=subprocess.run(args,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
                log.write(time.strftime('%Y-%m-%d %H:%M:%S')+f' {"startup" if startup else "desktop"} exit={result.returncode}\n');log.flush()
                if result.returncode==0:return 0
            return 1
        finally:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
if __name__=='__main__':raise SystemExit(main())
