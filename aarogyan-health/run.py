import os, sys, subprocess, venv, socket, time, webbrowser, urllib.request
from pathlib import Path
root=Path(__file__).resolve().parent
os.chdir(root/'backend')
vdir=root/'backend'/'.venv'
py=vdir/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
if not py.exists():
    print('Creating Python environment...', flush=True)
    venv.create(vdir, with_pip=True)
pipcheck=subprocess.run([str(py),"-m","pip","--version"],capture_output=True)
if pipcheck.returncode:
    print("Repairing missing pip...",flush=True)
    subprocess.check_call([str(py),"-m","ensurepip","--upgrade"])
check=subprocess.run([str(py),'-c','import fastapi,uvicorn,httpx,multipart,cryptography,pypdf'],capture_output=True)
if check.returncode:
    print('Installing dependencies. Internet connection required on first run.',flush=True)
    subprocess.check_call([str(py),'-m','pip','install','-r','requirements.txt'])
for port in range(8000,8020):
    with socket.socket() as s:
        try: s.bind(('127.0.0.1',port)); break
        except OSError: continue
else: raise RuntimeError('No free port between 8000 and 8019')
url=f'http://127.0.0.1:{port}'
print('Starting Aarogyan at '+url,flush=True)
p=subprocess.Popen([str(py),'-m','uvicorn','main:app','--host','127.0.0.1','--port',str(port)])
try:
    for _ in range(100):
        if p.poll() is not None: raise RuntimeError('Server exited; see error above.')
        try:
            with urllib.request.urlopen(url+'/api/config',timeout=1) as r:
                if r.status==200: break
        except OSError: time.sleep(.3)
    else: raise RuntimeError('Server did not become ready.')
    print('Ready: '+url,flush=True)
    webbrowser.open(url)
    sys.exit(p.wait())
except KeyboardInterrupt: pass
finally:
    if p.poll() is None: p.terminate(); p.wait()
