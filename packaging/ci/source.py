"""Create a release archive of HEAD plus the exact ozz gitlink, without local files."""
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
    def revision(ref):
        return subprocess.check_output(['git', 'rev-parse', '--verify', ref], text=True).strip()

    commit = revision('HEAD')
    release = version(tag, commit)
    module = 'deps/ozz-animation'
    pinned = revision(f'{commit}:{module}')
    with tempfile.TemporaryDirectory() as work:
        main = Path(work) / 'main.tar'
        ozz = Path(work) / 'ozz.tar'
        subprocess.run(['git', 'archive', '--prefix=domovushka/', '-o', main, commit], check=True)
        subprocess.run(['git', '-C', module, 'archive', f'--prefix=domovushka/{module}/',
                        '-o', ozz, pinned], check=True)
        subprocess.run(['tar', '--concatenate', '--file', main, ozz], check=True)
        with destination.open('wb') as output:
            subprocess.run(['gzip', '-n', '-c', main], stdout=output, check=True)
    return release


if __name__ == '__main__':
    print(archive(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ''))
