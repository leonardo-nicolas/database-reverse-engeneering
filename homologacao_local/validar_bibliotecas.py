"""Inspeciona e carrega DLLs locais sem abrir sessões Firebird ou Oracle."""
from __future__ import annotations

import argparse
import ctypes
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import winreg

from dbre.connectors import _connect_direct
from dbre.model import Profile

from .apoio import (
    BLOCKED, Blocked, Report, check, child, make_root, native_pe,
    parse_child, safe_error,
)

MODULE = 'homologacao_local.validar_bibliotecas'
ODBC_NAMES = ('SQL Server', 'ODBC Driver 17 for SQL Server', 'ODBC Driver 18 for SQL Server')


def dll_worker(operation, path):
    if operation == 'firebird-missing':
        try:
            _connect_direct(Profile(kind='firebird3', database='unused', client_library=str(path)))
        except FileNotFoundError as exc:
            return {'ok': 'Biblioteca fbclient' in str(exc), 'diagnostic': 'FileNotFoundError'}
        return {'ok': False, 'diagnostic': 'O aplicativo prosseguiu com caminho ausente.'}
    try:
        if operation == 'oracle':
            import oracledb
            oracledb.init_oracle_client(lib_dir=str(path.parent))
            return {'ok': not oracledb.is_thin_mode(), 'version': '.'.join(map(str, oracledb.clientversion()))}
        if operation == 'firebird-legacy':
            import fdb
            with os.add_dll_directory(str(path.parent)):
                api = fdb.load_api(fb_library_name=str(path))
                buf = ctypes.create_string_buffer(256)
                api.isc_get_client_version(buf)
            return {'ok': bool(buf.value), 'version': buf.value.decode('ascii', errors='replace')}
        if operation == 'firebird-modern':
            from firebird.driver import driver_config
            from firebird.driver.fbapi import get_api
            with os.add_dll_directory(str(path.parent)):
                driver_config.fb_client_library.value = str(path)
                version = get_api().util.get_client_version()
            return {'ok': True, 'version': '.'.join(map(str, version))}
        with os.add_dll_directory(str(path.parent)):
            ctypes.WinDLL(str(path))
        return {'ok': True, 'version': 'WinDLL'}
    except Exception as exc:
        message = str(exc)
        if 'DPI-1047' in message:
            code = 'DPI-1047'
        elif 'WinError 193' in message:
            code = 193
        else:
            code = getattr(exc, 'winerror', None)
        return {'ok': False, 'diagnostic': safe_error(exc), 'code': code}


def probe(operation, path):
    return parse_child(child(MODULE, '--worker', operation, '--work-file', path))


def get_odbc_registry():
    registrations = []
    for platform_name, view in (('x64', winreg.KEY_WOW64_64KEY), ('x86', winreg.KEY_WOW64_32KEY)):
        for name in ODBC_NAMES:
            registry_key = 'SOFTWARE\\ODBC\\ODBCINST.INI\\' + name
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, registry_key, 0, winreg.KEY_READ | view) as key:
                    value = winreg.QueryValueEx(key, 'Driver')[0]
            except FileNotFoundError:
                continue
            path = Path(os.path.expandvars(value))
            # Na visão x86, uma referência a System32 é redirecionada pelo WOW64.
            if platform_name == 'x86' and path.parent.name.lower() == 'system32':
                path = path.parent.with_name('SysWOW64') / path.name
            info = {'name': name, 'registry': platform_name, 'path': str(path)}
            if path.is_file():
                info['pe'] = native_pe(path)
            registrations.append(info)
    return registrations


def get_odbc_ps():
    shell = shutil.which('powershell.exe') or shutil.which('pwsh.exe')
    if not shell:
        raise Blocked('PowerShell indisponível.')
    script = ("$ErrorActionPreference = 'Stop'\n"
              "Get-OdbcDriver | Where-Object Name -Match '^SQL Server$|^ODBC Driver (17|18) for SQL Server$' | "
              "Select-Object Name,Platform,@{n='DLL';e={$_.Attribute.Driver}} | ConvertTo-Json -Compress")
    result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', script],
                            capture_output=True, check=False, timeout=20)
    if result.returncode:
        raise Blocked(f'Get-OdbcDriver devolveu saída {result.returncode}; consultar as visões de registro somente leitura.')
    data = json.loads(result.stdout.decode('oem'))
    return data if isinstance(data, list) else [data]


def program_files():
    return [Path(value) for name in ('ProgramFiles', 'ProgramFiles(x86)') if (value := os.environ.get(name))]


def firebird_paths(specified):
    found = set(path.resolve() for path in specified if path.is_file())
    for directory in program_files():
        root = directory / 'Firebird'
        if root.is_dir():
            found.update(path.resolve() for path in root.rglob('fbclient.dll'))
    for value in os.environ.get('PATH', '').split(os.pathsep):
        if 'firebird' in value.casefold() and (path := Path(value) / 'fbclient.dll').is_file():
            found.add(path.resolve())
    return sorted(found)


def oracle_paths(specified):
    found = {(path / 'oci.dll').resolve() for path in specified if (path / 'oci.dll').is_file()}
    for value in os.environ.get('PATH', '').split(os.pathsep):
        if any(word in value.casefold() for word in ('oracle', 'instantclient')):
            path = Path(value) / 'oci.dll'
            if path.is_file():
                found.add(path.resolve())
    for root in (*program_files(), Path.home() / 'Downloads', Path('C:/')):
        for pattern in ('Oracle/**/oci.dll', 'instantclient*/oci.dll', 'instantclient*/instantclient*/oci.dll'):
            found.update(path.resolve() for path in root.glob(pattern) if path.is_file())
    return sorted(found)


def library_probe(operation, path):
    arch = native_pe(path)
    result = probe(operation, path)
    check(result.get('ok'), f'{path}; PE {arch}; {result.get("diagnostic", "falha")}; '
          f'código {result.get("code", "indefinido")}.')
    return f'{path}; PE {arch}; API {operation}; versão {result["version"]}; PID separado.'


def reject_missing(operation, path, expected):
    check(not path.exists() and not path.parent.exists(), 'O diretório opcional de teste já existe.')
    result = probe(operation, path)
    if expected == 'FileNotFoundError':
        check(result.get('ok') and result['diagnostic'] == expected, 'Firebird não diagnosticou o caminho ausente.')
    else:
        check(not result.get('ok') and result.get('code') == expected, 'Oracle não diagnosticou o caminho ausente.')
    return f'{expected} verificado sem conexão e sem acessar DLL de sistema para o cenário.'


def reject_arch(operation, path):
    check(native_pe(path) == 'x86', 'A referência de arquitetura precisa ser x86.')
    result = probe(operation, path)
    check(not result.get('ok') and result.get('code') == 193,
          f'A DLL x86 não foi rejeitada como esperado: {result.get("diagnostic")}, código {result.get("code")}.')
    return f'{path}; DLL x86 rejeitada por processo x64 com erro Win32 193.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firebird-dll', action='append', default=[], type=Path)
    parser.add_argument('--oracle-dir', action='append', default=[], type=Path)
    parser.add_argument('--worker', help=argparse.SUPPRESS)
    parser.add_argument('--work-file', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(dll_worker(args.worker, args.work_file)))
        return 0
    report = Report('bibliotecas', make_root())
    report.environment['process_architecture'] = platform.machine()
    for package in ('fdb', 'firebird-driver', 'oracledb', 'pyodbc'):
        try:
            report.environment[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            report.environment[package] = 'ausente'

    def odbc_registry():
        import pyodbc
        installed = pyodbc.drivers()
        report.environment['pyodbc_drivers'] = [name for name in installed if name in ODBC_NAMES]
        found = get_odbc_registry()
        report.environment['registry_odbc'] = found
        for item in found:
            check(item.get('pe') == item['registry'], f'Visão ODBC e DLL divergem para {item["name"]}.')
            if item['pe'] == 'x64':
                check(item['name'] in installed, f'Driver x64 não aparece em pyodbc: {item["name"]}.')
        check(found, 'Nenhum driver SQL Server registrado para x86/x64.')
        return f'{len(found)} registros verificados pelo cabeçalho PE; lista de pyodbc correlacionada com a visão x64.'

    def odbc_ps():
        data = get_odbc_ps()
        report.environment['Get-OdbcDriver'] = data
        expected = {(record['name'], record['registry']) for record in report.environment.get('registry_odbc', [])}
        actual = {(item['Name'], 'x64' if '64' in item['Platform'] else 'x86') for item in data}
        check(expected == actual, 'Get-OdbcDriver diverge da enumeração das visões do registro.')
        return f'Get-OdbcDriver correlacionou {len(actual)} registros no Windows.'

    report.run('N01 Registro ODBC x86/x64 e pyodbc', 'REAL', odbc_registry)
    report.run('N02 Get-OdbcDriver', 'REAL', odbc_ps)
    for entry in report.environment.get('registry_odbc', []):
        if entry.get('pe') == 'x64' and entry['name'] != 'SQL Server':
            report.run(f'N03 Carga de {entry["name"]}', 'REAL',
                       lambda: library_probe('windll', Path(entry['path'])))
    x86_odbc = next((item for item in report.environment.get('registry_odbc', [])
                    if item.get('pe') == 'x86' and item['name'] == ODBC_NAMES[-1]), None)
    if x86_odbc:
        report.run('N04 Carga ODBC x86 em Python x64', 'REAL',
                   lambda: reject_arch('windll', Path(x86_odbc['path'])))
    else:
        report.add('N04 Carga ODBC x86 em Python x64', 'REAL', BLOCKED, 'Sem DLL ODBC 18 PE x86.')
    paths = firebird_paths(args.firebird_dll)
    report.environment['firebird_discovery'] = [{'path': str(path), 'pe': native_pe(path)} for path in paths]
    x64_fb = [path for path in paths if native_pe(path) == 'x64']
    legacy = [path for path in x64_fb if '2_5' in str(path)]
    modern = [path for path in x64_fb if '2_5' not in str(path)]
    if args.firebird_dll and not legacy:
        legacy = x64_fb[:1]
    for label, operation, selected in (('N05 FDB Firebird legado', 'firebird-legacy', legacy),
                                       ('N06 firebird-driver Firebird moderno', 'firebird-modern', modern)):
        if not selected:
            report.add(label, 'REAL', BLOCKED, 'DLL Firebird x64 correspondente não localizada.')
        for path in selected:
            report.run(label, 'REAL', lambda: library_probe(operation, path))
    x86_fb = next((path for path in paths if native_pe(path) == 'x86' and '2_5' not in str(path)), None)
    if x86_fb:
        report.run('N07 Firebird x86 em Python x64', 'REAL', lambda: reject_arch('windll', x86_fb))
    else:
        report.add('N07 Firebird x86 em Python x64', 'REAL', BLOCKED, 'DLL Firebird PE x86 não localizada.')
    report.run('N08 Caminho Firebird ausente', 'REAL', lambda: reject_missing(
        'firebird-missing', report.root / 'ausente' / 'fbclient.dll', 'FileNotFoundError'))
    oracle = oracle_paths(args.oracle_dir)
    report.environment['oracle_discovery'] = [{'path': str(path), 'pe': native_pe(path)} for path in oracle]
    if not oracle:
        report.add('N09 Oracle Thick', 'REAL', BLOCKED, 'oci.dll não localizada nos diretórios avaliados.')
    for path in oracle:
        report.run('N09 Oracle Thick', 'REAL', lambda: library_probe('oracle', path))
    report.run('N10 Caminho Oracle ausente', 'REAL', lambda: reject_missing(
        'oracle', report.root / 'ausente' / 'oci.dll', 'DPI-1047'))
    return report.finish()


if __name__ == '__main__':
    raise SystemExit(main())
