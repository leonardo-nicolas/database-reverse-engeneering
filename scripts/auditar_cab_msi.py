"""Confere os bytes extraídos do CAB com a entrada Flet já auditada."""

import argparse
import hashlib
from pathlib import Path
import re
import xml.etree.ElementTree as ET

NS = {'w': 'http://wixtoolset.org/schemas/v4/wxs'}


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def verify(build: Path, generated: Path, extracted: Path, notes: Path) -> int:
    root = build.resolve(strict=True)
    expected = {}
    for item in ET.parse(generated).getroot().findall('.//w:File', NS):
        file_id = item.attrib['Id']
        source = Path(item.attrib['Source'])
        verified = source.resolve(strict=True)
        if (not re.fullmatch(r'MainExe|F_[0-9a-f]{40}', file_id, re.IGNORECASE)
                or file_id in expected or verified != source or not verified.is_relative_to(root)):
            raise ValueError('Identidade ou caminho da colheita divergente.')
        expected[file_id] = verified
    build_files = {path for path in root.rglob('*') if path.is_file()}
    if set(expected.values()) != build_files or len(expected) != len(build_files):
        raise ValueError('A colheita não corresponde ao conjunto completo de arquivos Flet.')
    expected['DBREReleaseNotes'] = notes
    files = extracted / 'File'
    actual = {path.name: path for path in files.iterdir()}
    if actual.keys() != expected.keys():
        raise ValueError('O CAB não corresponde à tabela dos arquivos selecionados.')
    for file_id, path in actual.items():
        if not path.is_file() or path.is_symlink() or checksum(path) != checksum(expected[file_id]):
            raise ValueError('O CAB contém um conteúdo divergente.')
    return len(expected)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('generated', type=Path)
    parser.add_argument('extracted', type=Path)
    parser.add_argument('notes', type=Path)
    args = parser.parse_args()
    try:
        count = verify(args.build, args.generated, args.extracted, args.notes)
    except (OSError, ET.ParseError, ValueError, KeyError):
        print('ERRO: não foi possível comprovar a identidade dos arquivos do CAB MSI.')
        return 1
    print(f'CAB MSI verificado byte a byte | arquivos={count}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
