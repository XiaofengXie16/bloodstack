"""Download the pinned upstream sources into a new local benchmark directory."""
from pathlib import Path
import subprocess
import tempfile

root = Path.home() / "Library/Caches/bloodstack/sources"
root.mkdir(parents=True, exist_ok=True)
for name, repo, rev in [
    ("grafana", "grafana/grafana", "598e0338d5374d6bc404b02a58094132c5eeceb8"),
    ("posthog", "PostHog/posthog", "42f4d6bbe1817666f5233ed03373103eefb1c71e"),
    ("devstack", "openedx-unsupported/devstack", "48096774f246461884af715707b200117027f72e"),
]:
    if (root / name).exists():
        raise SystemExit(f"Already exists: {root / name}. Choose a clean checkout.")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        archive = Path(tmp) / "source.tar.gz"
        dst = Path(tmp) / name
        dst.mkdir()
        subprocess.run(["curl", "-fsSL", "--retry", "3",
                        f"https://codeload.github.com/{repo}/tar.gz/{rev}", "-o", archive], check=True)
        subprocess.run(["tar", "xzf", archive, "--strip-components=1", "-C", dst], check=True)
        dst.rename(root / name)

source = root / "posthog/production.Dockerfile"
archive_sources = ("printf 'deb http://archive.debian.org/debian bullseye main\\n"
                   "deb http://archive.debian.org/debian-security bullseye-security main\\n' "
                   ">/etc/apt/sources.list && rm -f /etc/apt/sources.list.d/debian.sources && apt-get update")
source.with_name("compat.Dockerfile").write_text(source.read_text().replace("apt-get update", archive_sources))
