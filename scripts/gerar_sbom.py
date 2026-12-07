"""Generate separate CycloneDX inventories from the actual payload and lab sites."""
import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import tomllib
from urllib.parse import quote

from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
NATIVE_EXTENSIONS = frozenset({'.exe', '.dll', '.pyd', '.dylib', '.so', '.ttf', '.otf', '.ttc', '.frag', '.bin'})
BUILD_ROOTS = ('flet-cli', 'flet-platform-assets', 'pip', 'setuptools', 'wheel')
AUDITED_LICENSES = {
    ('odfpy', '1.4.1'): ('Apache-2.0 OR GPL-2.0-or-later', 'licenses/python/odfpy-1.4.1/fonte'),
    ('sqlcipher3', '0.6.5'): ('Zlib', 'licenses/python/sqlcipher3-0.6.5/licenses/LICENSE'),
}


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def distributions(paths):
    return {canonicalize_name(d.metadata['Name']): d for d in metadata.distributions(path=list(map(str, paths)))
            if d.metadata.get('Name') and canonicalize_name(d.metadata['Name']) != 'dbre'}


def requirements(dist):
    for declaration in dist.requires or ():
        req = Requirement(declaration)
        if not req.marker or req.marker.evaluate({'extra': ''}):
            yield canonicalize_name(req.name)


def closure(roots, available):
    found = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in available and name not in found:
            found.add(name)
            pending.extend(requirements(available[name]))
    return found


def wheel_component(name, dist, wheel_hash=None):
    version = dist.version
    url = 'https://pypi.org/project/' + name + '/' + quote(version, safe='') + '/'
    comp = {'type': 'library', 'name': dist.metadata['Name'], 'version': version,
            'bom-ref': 'pkg:pypi/' + name + '@' + version, 'purl': 'pkg:pypi/' + name + '@' + version,
            'externalReferences': [{'type': 'distribution', 'url': url}],
            'properties': [{'name': 'dbre:inventory:evidence', 'value': 'installed dist-info'}]}
    declared = dist.metadata.get('License-Expression') or dist.metadata.get('License', '').strip()
    audited = AUDITED_LICENSES.get((name, version))
    if not declared and audited:
        declared, evidence = audited
        comp['properties'].append({'name': 'dbre:license:evidence', 'value': evidence})
    if declared:
        try:
            comp['licenses'] = [{'expression': str(canonicalize_license_expression(declared))}]
        except InvalidLicenseExpression:
            comp['properties'].append({'name': 'dbre:license:metadata', 'value': declared.splitlines()[0][:240]})
    if 'licenses' not in comp:
        comp['properties'].extend({'name': 'dbre:license:classifier', 'value': label}
                                  for label in dist.metadata.get_all('Classifier', ()) if label.startswith('License ::'))
    comp['properties'].extend({'name': 'dbre:license:declared-file', 'value': filename}
                              for filename in dist.metadata.get_all('License-File', ()))
    if wheel_hash:
        comp['hashes'] = [{'alg': 'SHA-256', 'content': wheel_hash}]
    return comp


def native_components(payload):
    for file in sorted(payload.rglob('*')):
        if (not file.is_file() or file.is_symlink()
                or (file.suffix.lower() not in NATIVE_EXTENSIONS
                    and file.name not in ('NOTICES.Z', 'app.zip', 'AssetManifest.bin')
                    and '.so.' not in file.name)):
            continue
        relative = file.relative_to(payload).as_posix()
        component = {'type': 'file', 'bom-ref': 'file:' + relative, 'name': relative,
                     'hashes': [{'alg': 'SHA-256', 'content': sha256(file)}]}
        if file.suffix.lower() in ('.exe', '.dll', '.pyd'):
            import pefile
            try:
                pe = pefile.PE(str(file), fast_load=True)
                try:
                    pe.parse_data_directories(directories=[
                        pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE'],
                        pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT'],
                    ])
                    component['properties'] = [{'name': 'dbre:pe:machine', 'value': hex(pe.FILE_HEADER.Machine)}]
                    info = getattr(pe, 'VS_FIXEDFILEINFO', [])
                    if info:
                        high, low = info[0].FileVersionMS, info[0].FileVersionLS
                        component['version'] = '.'.join(map(str, (high >> 16, high & 65535, low >> 16, low & 65535)))
                    for lib in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', ()):
                        component['properties'].append({'name': 'dbre:pe:import', 'value': lib.dll.decode('ascii')})
                finally:
                    pe.close()
            except (pefile.PEFormatError, UnicodeError) as error:
                component.setdefault('properties', []).append({'name': 'dbre:pe:error', 'value': type(error).__name__})
        yield component


def write_sbom(args):
    available = distributions(args.site)
    core = distributions(args.core_site)
    selected = set(available)
    root_deps = {canonicalize_name(Requirement(req).name) for req in PROJECT['dependencies']
                 if not Requirement(req).marker or Requirement(req).marker.evaluate()}
    if args.mode == 'build':
        selected = closure(BUILD_ROOTS, available) - set(core)
    if args.mode == 'installed':
        selected -= set(core)
    hashes = {}
    for path in args.wheel_manifest:
        for wheel in json.loads(path.read_text(encoding='utf-8'))['wheels']:
            hashes[(wheel['name'], wheel['version'])] = wheel['sha256']
    packages = {n: wheel_component(n, available[n], hashes.get((n, available[n].version))) for n in sorted(selected)}
    components = list(packages.values())
    if args.mode == 'runtime' and args.payload:
        components.extend(native_components(args.payload))
    if args.mode == 'optional':
        for declaration in PROJECT['optional-dependencies']['drivers']:
            req = Requirement(declaration)
            name = canonicalize_name(req.name)
            version = next(iter(req.specifier)).version
            comp = {'type': 'library', 'name': name, 'version': version, 'scope': 'optional',
                    'bom-ref': f'pkg:pypi/{name}@{version}', 'purl': f'pkg:pypi/{name}@{version}',
                    'externalReferences': [{'type': 'distribution', 'url': f'https://pypi.org/project/{name}/{version}/'}],
                    'properties': [{'name': 'dbre:inventory:evidence', 'value': 'release catalog; platform availability varies'}]}
            components.append(comp)
    for spec in args.tool:
        name, version = spec.split('==', 1)
        components.append({'type': 'application', 'name': name, 'version': version, 'bom-ref': 'tool:' + name})
    root_ref = 'dbre:' + PROJECT['version'] + ':' + args.mode
    dependencies = [{'ref': root_ref, 'dependsOn': [
        c['bom-ref'] for n, c in packages.items() if args.mode != 'runtime' or n in root_deps]}]
    dependencies.extend({'ref': c['bom-ref'], 'dependsOn': [packages[dep]['bom-ref']
                        for dep in sorted(set(requirements(available[n])) & packages.keys())]}
                        for n, c in packages.items())
    bom = {'$schema': 'https://cyclonedx.org/schema/bom-1.6.schema.json', 'bomFormat': 'CycloneDX', 'specVersion': '1.6',
           'version': 1, 'metadata': {'component': {
               'type': 'application', 'name': 'DBRE', 'version': PROJECT['version'], 'bom-ref': root_ref,
               'properties': [{'name': 'dbre:inventory:scope', 'value': args.mode},
                              {'name': 'dbre:source:commit', 'value': args.commit}]}},
           'components': components, 'dependencies': dependencies}
    args.output.write_text(json.dumps(bom, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'CycloneDX {args.mode}: {len(components)} componentes.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('runtime', 'development', 'build', 'optional', 'installed'), required=True)
    parser.add_argument('--site', action='append', type=Path, default=[])
    parser.add_argument('--core-site', action='append', type=Path, default=[])
    parser.add_argument('--payload', type=Path)
    parser.add_argument('--wheel-manifest', action='append', type=Path, default=[])
    parser.add_argument('--tool', action='append', default=[])
    parser.add_argument('--commit', required=True)
    parser.add_argument('--output', type=Path, required=True)
    write_sbom(parser.parse_args())


if __name__ == '__main__':
    main()
