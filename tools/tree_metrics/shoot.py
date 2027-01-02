import sys, asyncio, subprocess, time, os, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'scripts'))
from smoke_browser import Browser, find_chrome, free_port, wait_http
out = sys.argv[1]; kinds = sys.argv[2:]
port = free_port()
here = os.path.dirname(os.path.abspath(__file__))
site = tempfile.mkdtemp()      # the lab page, and the game's web folder as /static
os.symlink(os.path.join(here, 'lab.html'), os.path.join(site, 'lab.html'))
os.symlink(os.path.abspath(os.environ.get('TREE_WEB', os.path.join(here, '..', '..', 'simbici', 'web'))), os.path.join(site, 'static'))
srv = subprocess.Popen([sys.executable, '-m', 'http.server', str(port), '-d', site], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
async def main():
    wait_http(f'http://localhost:{port}/index.html')
    b = Browser(find_chrome(None), Path(tempfile.mkdtemp()), "960,600", gl="swiftshader")
    await b.start()
    try:
        for k in kinds:
            for i in range(6):
                await b.cmd("Page.navigate", url=f"http://localhost:{port}/lab.html?kind={k}&one={i}&t={time.time()}"+os.environ.get("EXTRA",""))
                await b.until("window.done === true", 180, "lab", "String(window.err)")
                await b.shot(Path(f'{out}-{k}-{i}.png'))
    finally:
        await b.close()
try: asyncio.run(main())
finally: srv.kill()
