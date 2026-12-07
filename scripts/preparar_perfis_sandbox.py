"""Prepare verified offline wheels for the two Windows Sandbox accounts."""
import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dbre import optional_drivers as od


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='Diretório exclusivo e ignorado do laboratório.')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700)
    windows = od.WINDOWS_PYTHON.get('win-amd64')
    name = 'python-3.14.10-embed-amd64.zip'
    od._download('https://www.python.org/ftp/python/3.14.10/' + name,
                 output / name, windows[1], {'www.python.org'})
    pip = 'pip-' + od.PIP_VERSION + '-py3-none-any.whl'
    official = od._pypi_files('pip', od.PIP_VERSION)[pip]
    od._download(official['url'], output / pip, od.PIP_SHA256, {'files.pythonhosted.org'})
    matrix = {}
    with TemporaryDirectory(dir=output) as scratch:
        manager = od.DriverManager(Path(scratch) / 'drivers')
        for key in ('postgres', 'ssh', 'oracle', 'db2'):
            prepared = manager.prepare(key)
            wheel_dir = output / key
            wheel_dir.mkdir()
            matrix[key] = {'external': prepared.external, 'wheels': {}}
            for wheel in prepared.wheels:
                shutil.copyfile(wheel.path, wheel_dir / wheel.path.name)
                matrix[key]['wheels'][wheel.path.name] = {'digests': {'sha256': wheel.sha256}}
            manager.cancel(prepared)
    (output / 'matrix.json').write_text(json.dumps(matrix, indent=2), encoding='utf-8')
    print('Quatro conjuntos de wheels oficiais preparados para o Sandbox offline.')


if __name__ == '__main__':
    main()
