"""Package committed production sources and their non-system DLL dependencies."""
import argparse
import sys
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--build', type=Path, default=ROOT / 'build-release')
p.add_argument('--framework', type=Path, default=ROOT / 'vbrecomp')
p.add_argument('--ui', type=Path, default=ROOT / 'recomp-ui')
p.add_argument('--net', type=Path, help='Shared Net checkout; defaults to the build cache path')
p.add_argument('--juice', type=Path, help='Exact libjuice source tree used by the ICE build')
p.add_argument('--review', action='store_true', help='Package a qualified review build with local diagnostic tools')
p.add_argument('--toolchain', type=Path, default=Path('C:/msys64/mingw64/bin'))
p.add_argument('--out', type=Path, default=ROOT / 'dist')
p.add_argument('--git', default='C:/Program Files/Git/cmd/git.exe')
args = p.parse_args()
args.build = args.build.resolve()
args.framework = args.framework.resolve()
args.ui = args.ui.resolve()
args.out = args.out.resolve()
args.out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(args.framework / 'tools'))
from release_common import validate_cache, validate_sources, verify_members, staging, copy_dll_closure, dependency_notices, archive_stage
cache = (args.build / 'CMakeCache.txt').read_text()
def cache_path(name):
    match = re.search(rf'^{re.escape(name)}:[^=]+=(.+)$', cache, re.MULTILINE)
    if not match:raise SystemExit(f'Missing dependency source path: {name}')
    return Path(match[1]).resolve()
net_enabled = 'ZERO_RACERS_NETPLAY:BOOL=ON' in cache
ice_enabled = net_enabled and 'RNET_ENABLE_ICE:BOOL=ON' in cache
if net_enabled:args.net = (args.net or cache_path('RECOMP_NET_ROOT')).resolve()
if ice_enabled:args.juice = (args.juice or cache_path('libjuice_SOURCE_DIR')).resolve()
validate_cache(cache, [('ZERO_RACERS_UI', 'ON'), ('VBRECOMP_DEBUG_TOOLS', 'ON' if args.review else 'OFF'), ('VBRECOMP_CPUHOOK', 'OFF')], [('CMAKE_HOME_DIRECTORY', ROOT), ('VBRECOMP_ROOT', args.framework), ('RECOMP_UI_ROOT', args.ui)])

def git(path, *command):
    return subprocess.check_output([args.git, '-C', str(path), *command], text=True).strip()

validate_sources(ROOT, [('vbrecomp', args.framework), ('recomp-ui', args.ui)], args.git)
if net_enabled:
    if git(args.net, 'status', '--porcelain'):
        raise SystemExit('Commit shared Net changes before packaging')
    if git(args.framework, 'rev-parse', 'HEAD:lib/recomp-net') != git(args.net, 'rev-parse', 'HEAD'):
        raise SystemExit('Shared Net source does not match the engine pin')

exe = args.build / 'vbrecomp/runtime/ZeroRacersVirtualBoyRecomp.exe'
sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
mod_source = ROOT / 'mods/full-color'
manifest = tomllib.loads((mod_source / 'manifest.toml').read_text(encoding='utf-8'))
if any(feature.get('default_enabled', False) and feature['id'] != 'widescreen' for feature in manifest['feature']):
    raise SystemExit('The bundled color mod must be opt-in')
mod = args.build / 'mod-packages' / f"zero-racers-full-color-{manifest['version']}.vbmod"
expected_files = {path.relative_to(mod_source).as_posix(): path
                  for path in mod_source.rglob('*') if path.is_file()}
verify_members(mod, expected_files)
info = {'version': (ROOT / 'VERSION').read_text().strip(),
        'game_commit': git(ROOT, 'rev-parse', 'HEAD'),
        'framework_commit': git(args.framework, 'rev-parse', 'HEAD'),
        'ui_commit': git(args.ui, 'rev-parse', 'HEAD'),
        'configuration': ('Review, Release, recomp-ui, local diagnostic tools, CPU trace disabled' if args.review
                          else 'Release, recomp-ui, native dispatch, TCP/CPU trace disabled'),
        'netplay': net_enabled, 'ice': ice_enabled,
        'executable_sha256': sha(exe),
        'default_internal_resolution': 4,
        'default_color_enabled': False,
        'optional_mod': {'file': mod.name, 'id': manifest['id'],
                         'version': manifest['version'], 'sha256': sha(mod)}}
multi_source=ROOT/'mods/multiplayer'
multi_manifest=tomllib.loads((multi_source/'manifest.toml').read_text(encoding='utf-8'))
if any(f.get('default_enabled',False) for f in multi_manifest['feature']):
    raise SystemExit('Multiplayer must be opt-in')
multi=args.build/'mod-packages'/f"zero-racers-multiplayer-{multi_manifest['version']}.vbmod"
sources={p.relative_to(multi_source).as_posix():p for p in multi_source.rglob('*') if p.is_file()}
verify_members(multi, sources)
info['multiplayer_mod']={'file':multi.name,'id':multi_manifest['id'],'version':multi_manifest['version'],
                         'sha256':sha(multi),'default_enabled':False,'preinstalled':True}

with staging(args.out, 'zero-racers-release-') as stage:
    shutil.copy2(exe, stage / exe.name)
    shutil.copytree(exe.parent / 'assets', stage / 'assets')
    shutil.copy2(mod, stage / mod.name)
    shutil.copy2(multi,stage/multi.name)
    shutil.copytree(multi_source,stage/'mods/packages'/multi_manifest['id']/multi_manifest['version'])
    licenses = stage / 'licenses'
    shutil.copytree(ROOT / 'assets/licenses', licenses)
    for source, dest in [(ROOT / 'LICENSE.md', 'project.txt'),
                         (args.framework / 'LICENSE', 'vbrecomp.txt'),
                         (args.ui / 'LICENSE', 'recomp-ui.txt'),
                         (args.framework / 'runtime/licenses/snes-mod-runtime.txt', 'snes-mod-runtime.txt'),
                         (args.ui / 'src/third_party/imgui/LICENSE.txt', 'imgui.txt'),
                         (args.framework / 'runtime/external/SDL2/COPYING.txt', 'SDL2.txt')]:
        shutil.copy2(source, licenses / dest)
    shutil.copy2(args.framework / 'lib/retcomm-rbengine/LICENSE', licenses / 'retcomm-rbengine.txt')
    if net_enabled:
        shutil.copy2(args.net / 'LICENSE', licenses / 'recomp-net.txt')
        info['net_commit'] = git(args.net, 'rev-parse', 'HEAD')
    if ice_enabled:
        shutil.copy2(args.juice / 'LICENSE', licenses / 'libjuice-MPL-2.0.txt')
        # Ship the exact source form beside the statically linked executable.
        # FetchContent's release tree contains no build outputs or Git database.
        juice_archive = stage / 'libjuice-source.zip'
        with zipfile.ZipFile(juice_archive, 'w', zipfile.ZIP_DEFLATED) as source_zip:
            for source in sorted(args.juice.rglob('*')):
                relative = source.relative_to(args.juice)
                if source.is_file() and '.git' not in relative.parts:
                    source_zip.write(source, Path('libjuice') / relative)
        info['libjuice_source_sha256'] = sha(juice_archive)
    info['dlls'] = copy_dll_closure(exe, stage, args.toolchain)
    info['dependencies'] = dependency_notices(args.framework, stage, args.git)
    (stage / 'build-info.json').write_text(json.dumps(info, indent=2) + '\n')
    shutil.copy2(ROOT / 'README.md', stage / 'README.md')
    shutil.copytree(ROOT / 'docs', stage / 'docs')
    (stage / 'README.txt').write_text('Zero Racers Recompiled ' + info['version'] + '\n\n'
        'Extract the entire ZIP. Run ZeroRacersVirtualBoyRecomp.exe, select your\n'
        'own extracted Zero Racers .vb cartridge, and press Play. No ROM included.\n'
        f'Optional color: in Mods, install {mod.name}, then enable Wireframe color.\n'
        'Color is OFF by default. Disable it to restore native red.\n'
        'Multiplayer: enable Multiplayer / VS (Experimental) on Mods before launching.\n'
        'The bundled Multiplayer package is installed but OFF by default.\n'
        'New settings default to 4x internal resolution; existing choices are preserved.\n'
        'Keyboard: arrows, WASD, X/Z, Q/E, Enter/Right Shift. Escape: settings.\n'
        'Keep vbrecomp.cfg, saves/ and mods/ when updating. See README.md.\n')
    archive = args.out / ('ZeroRacersVirtualBoyRecomp-versus-review-windows-x64.zip' if args.review
                          else 'ZeroRacersVirtualBoyRecomp-windows-x64.zip')
    archive_stage(stage, archive, forbidden=('.vb', '.vboy', '.cfg', '.sav', '.src'))
shutil.copy2(mod, args.out / mod.name)
shutil.copy2(multi,args.out/multi.name)
(args.out / 'SHA256SUMS.txt').write_text(''.join(
    f'{sha(path)}  {path.name}\n' for path in (archive, args.out / mod.name,args.out/multi.name)))
print(json.dumps({'archive': str(archive), 'bytes': archive.stat().st_size, **info}, indent=2))
