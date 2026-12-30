"""Create a release archive of HEAD without local or ignored files."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def version(tag, commit):
    if not tag:
        return '0.0.0+git' + commit[:12]
    match = re.fullmatch(r'v?(\d+\.\d+\.\d+)(?:-(alpha|beta|rc)\.(\d+))?', tag, re.ASCII)
    if not match:
        raise ValueError('Expected a release tag like v1.2.3 or v1.2.3-rc.1')
    base, stage, number = match.groups()
    return f'{base}~{stage}.{number}' if stage else base


def archive(destination, tag):
    commit = subprocess.check_output(['git', 'rev-parse', '--verify', 'HEAD'], text=True).strip()
    release = version(tag, commit)
    with tempfile.TemporaryDirectory() as work:
        main = Path(work) / 'main.tar'
        subprocess.run(['git', 'archive', '--prefix=domovushka/', '-o', main, commit], check=True)
        with destination.open('wb') as output:
            subprocess.run(['gzip', '-n', '-c', main], stdout=output, check=True)
    return release


if __name__ == '__main__':
    print(archive(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ''))
