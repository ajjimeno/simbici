"""Download the photos the ranges were measured on (sources.json: Wikimedia Commons thumbnails)
into $TREE_WORK/photos, slowly (Commons rate-limits)."""
import json, os, subprocess, time
here = os.path.dirname(os.path.abspath(__file__))
work = os.environ.get('TREE_WORK', os.path.join(here, 'work'))
os.makedirs(os.path.join(work, 'photos'), exist_ok=True)
for name, s in json.load(open(os.path.join(here, 'sources.json'))).items():
    out = os.path.join(work, 'photos', name + '.jpg')
    if os.path.exists(out): continue
    subprocess.run(['curl', '-s', '-A', 'simbici-research/1.0', '-o', out, s['thumb']], check=True)
    time.sleep(1.5)
