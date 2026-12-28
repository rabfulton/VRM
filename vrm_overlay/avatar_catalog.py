"""Validated local starter avatars and their matching animation libraries."""
import json
import hashlib
import os
from pathlib import Path
import tempfile
from .paths import checkout_root, data_home, resource_directory

ROOT=resource_directory()
STARTER=ROOT/'assets/starter'


def _writable_animations(source):
    """Seed stable user copies atomically; never replace existing files on upgrades."""
    destination = data_home() / 'domovushka/starter' / source.relative_to(STARTER)
    destination.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.iterdir()):
        if not path.is_file() or path.suffix not in ('.vrma', '.glb', '.cfg'):
            continue
        target = destination / path.name
        if target.exists():
            continue
        fd, temporary = tempfile.mkstemp(prefix='.seed-', dir=destination)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(path.read_bytes())
            try:
                os.link(temporary, target)
            except FileExistsError:
                pass
        finally:
            os.unlink(temporary)
    version = hashlib.sha256((STARTER / 'manifest.json').read_bytes()).hexdigest()
    fd, temporary = tempfile.mkstemp(prefix='.version-', dir=destination)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(version + '\n')
        os.replace(temporary, destination / '.packaged-version')
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return destination


def starter_avatars(*, writable=False):
    try:catalog=json.loads((STARTER/'catalog.json').read_text())
    except (OSError,ValueError):return []
    if not isinstance(catalog,dict) or not isinstance(catalog.get('avatars'),list):return []
    rows=[]
    for entry in catalog.get('avatars',[]):
        if not isinstance(entry,dict) or not all(isinstance(entry.get(k),str) for k in ('name','model','animations','rig')):continue
        model=(STARTER/entry['model']).resolve()
        animations=(STARTER/entry['animations']).resolve()
        if model.is_relative_to(STARTER) and animations.is_relative_to(STARTER) and model.is_file() and animations.is_dir():
            if writable and (checkout_root() is None or os.environ.get('VRM_DATA_DIR')):
                animations = _writable_animations(animations)
            rows.append(dict(name=entry['name'],path=str(model),animations=str(animations),rig=entry['rig'],camera=entry.get('camera',{})))
    return rows


def featured_avatars():
    """Creator pages and original preview URLs, cached privately by the gallery."""
    rows = []
    thumbnails = Path(__file__).parent / 'thumbnails'
    project = 'https://github.com/rabfulton/VRM/blob/master/'
    bundled = {
        'anime.vrm': dict(id='starter-anime', author='VRoid / pixiv',
                          thumbnail=(thumbnails / 'starter.png').as_uri(),
                          description='Sendagaya Shibu · A ready-to-use anime companion with matching motions.',
                          source_url='https://vroid.pixiv.help/hc/en-us/articles/4402614652569',
                          license='CC0 · legacy AvatarSample_1 release', license_url=''),
        'vespa.vrm': dict(id='starter-vespa', author='Robert Fulton',
                          thumbnail=(thumbnails / 'vespa.png').as_uri(),
                          description='A gothic companion with garnet eyes, flowing black hair and a lace dress.',
                          source_url=project + 'assets/starter/NOTICE.md',
                          license='MIT · includes a CC0 base by VRoid Project / pixiv',
                          license_url=project + 'LICENSE'),
    }
    for entry in starter_avatars():
        details = bundled.get(Path(entry['path']).name)
        if details and entry['rig'] == 'humanoid':
            rows.append(dict(entry, **details, kind='bundled', badge='Included', instructions=''))
    common = dict(kind='featured', path='', rig='humanoid', license_url='')
    rows.extend([
        dict(common, id='rian', name='Rian', author='RomanticSpica', badge='Free · VRM',
             thumbnail='https://booth.pximg.net/b7d6891c-b86d-40b8-bdd3-f18b7cc6dc44/i/8165924/da3731bc-5354-4264-9ca1-430b61b0ae16_base_resized.jpg',
             source_url='https://booth.pm/ja/items/8165924',
             description='An original VRoid character, with VRM 0 and VRM 1 downloads.',
             license='Creator terms · personal streaming allowed; no redistribution.',
             instructions='Download Rian0.0.vrm (the dressed model), then import it here. Review the creator’s current terms on BOOTH.'),
        dict(common, id='amane', name='Amane', author='yousoron-shop', badge='Free · VRM',
             thumbnail='https://booth.pximg.net/2f2f3fb5-3ccf-4d8f-b9fb-95d5075ae0ec/i/4911831/2e59da3b-e05a-4cdd-8962-a4bdbbfa0125_base_resized.jpg',
             source_url='https://booth.pm/ja/items/4911831',
             description='Four outfit variants, supplied as individual VRMs or a ZIP.',
             license='Creator terms · modification and commercial use allowed; no resale.',
             instructions='Download Type01.vrm or allType.zip. Import it here and choose an outfit if using the ZIP. Review the current BOOTH terms.'),
        dict(common, id='keiro', name='Keiro', author='Neomemo', badge='Paid · VRM',
             thumbnail='https://booth.pximg.net/cdd88825-6dd2-4b0c-a162-5f25d01ebb32/i/5992845/8792166f-ba82-44c9-9778-311c295dc9f6_base_resized.jpg',
             source_url='https://booth.pm/ja/items/5992845',
             description='A small biped animal character, supplied with a VRM 0 model.',
             license='Creator terms · personal purchase; no redistribution or resale.',
             instructions='Purchase from the creator, download the supplied VRM or ZIP, then import it here. Use the VRM rather than the Unity package.'),
    ])
    return rows
