"""Resolve the service trees used by devstack to August 2023 snapshots."""
from pathlib import Path
from urllib.request import urlopen
import json
import re

root = Path.home() / "Library/Caches/bloodstack/sources"
repos = sorted(set(re.findall(r'https://github.com/openedx/([\w.-]+)\.git', (root / 'devstack/repo.sh').read_text())))
pins = []
for name in repos:
    url = f"https://api.github.com/repos/openedx/{name}/commits?until=2023-08-14T23:59:59Z&per_page=1"
    with urlopen(url, timeout=30) as response:
        sha = json.load(response)[0]['sha']
    assert re.fullmatch('[0-9a-f]{40}',sha)
    pins.append(f"{name} {sha}\n")
(root / 'service-pins.txt').write_text(''.join(pins))
print(len(pins), 'service commits')
