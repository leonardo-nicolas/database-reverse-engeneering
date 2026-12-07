"""Enable long paths in the unsigned Windows runner before payload/MSI auditing.

Preserve every original manifest resource and its language, along with all
other PE resources. Never modify an already signed executable.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import tempfile
from xml.dom import minidom

ASM3 = 'urn:schemas-microsoft-com:asm.v3'
SETTINGS = 'http://schemas.microsoft.com/SMI/2016/WindowsSettings'
XMLNS = 'http://www.w3.org/2000/xmlns/'


def _children(parent, namespace, name):
    return [node for node in parent.childNodes
            if node.nodeType == node.ELEMENT_NODE
            and node.namespaceURI == namespace and node.localName == name]


def _child(parent, namespace, name, prefix, *, create):
    matches = _children(parent, namespace, name)
    if len(matches) > 1:
        raise ValueError('Manifesto contém elementos duplicados: ' + name)
    if matches:
        return matches[0]
    if not create:
        return None
    node = parent.ownerDocument.createElementNS(namespace, prefix + ':' + name)
    node.setAttributeNS(XMLNS, 'xmlns:' + prefix, namespace)
    parent.appendChild(node)
    return node


def _parse(raw):
    # Some PE resources end in a NUL; leave UTF-16 code units intact.
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        while raw.endswith(b'\x00\x00') and len(raw) >= 4:
            raw = raw[:-2]
    else:
        raw = raw.rstrip(b'\x00')
    return minidom.parseString(raw)


def _setting(doc, *, create):
    root = doc.documentElement
    if root.localName != 'assembly':
        raise ValueError('Manifesto PE inesperado.')
    application = _child(root, ASM3, 'application', 'asmv3', create=create)
    if application is None:
        return None
    settings = _child(application, ASM3, 'windowsSettings', 'asmv3', create=create)
    if settings is None:
        return None
    return _child(settings, SETTINGS, 'longPathAware', 'ws2016', create=create)


def long_path_enabled(raw):
    node = _setting(_parse(raw), create=False)
    if node is None:
        return False
    return ''.join(child.data for child in node.childNodes
                   if child.nodeType in (child.TEXT_NODE, child.CDATA_SECTION_NODE)).strip().lower() == 'true'


def enable_manifest(raw):
    if long_path_enabled(raw):
        return raw
    doc = _parse(raw)
    node = _setting(doc, create=True)
    for child in list(node.childNodes):
        node.removeChild(child)
    node.appendChild(doc.createTextNode('true'))
    updated = doc.toxml(encoding='utf-8')
    if not long_path_enabled(updated):
        raise ValueError('Não foi possível verificar a declaração longPathAware.')
    return updated


def read_manifests(exe):
    import pefile
    pe = pefile.PE(str(exe))
    try:
        security = pe.OPTIONAL_HEADER.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_SECURITY']]
        resources = {}
        for resource in pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if resource.id != 24:
                continue
            for item in resource.directory.entries:
                if item.id != 1:
                    continue
                for language in item.directory.entries:
                    data = language.data.struct
                    if language.id is None or language.id in resources:
                        raise ValueError('Idioma inesperado no manifesto PE.')
                    resources[language.id] = pe.get_data(data.OffsetToData, data.Size)
        if not resources:
            raise ValueError('Manifesto de processo RT_MANIFEST #1 não localizado.')
        return resources, bool(security.VirtualAddress or security.Size)
    finally:
        pe.close()


def _update_resources(exe, resources):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    begin = kernel.BeginUpdateResourceW
    begin.argtypes = (wintypes.LPCWSTR, wintypes.BOOL)
    begin.restype = wintypes.HANDLE
    update = kernel.UpdateResourceW
    update.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                       wintypes.WORD, ctypes.c_void_p, wintypes.DWORD)
    update.restype = wintypes.BOOL
    end = kernel.EndUpdateResourceW
    end.argtypes = (wintypes.HANDLE, wintypes.BOOL)
    end.restype = wintypes.BOOL
    handle = begin(str(exe), False)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        for language, raw in resources.items():
            buffer = ctypes.create_string_buffer(raw)
            if not update(handle, ctypes.c_void_p(24), ctypes.c_void_p(1),
                          language, ctypes.cast(buffer, ctypes.c_void_p), len(raw)):
                raise ctypes.WinError(ctypes.get_last_error())
    except BaseException:
        end(handle, True)
        raise
    if not end(handle, False):
        raise ctypes.WinError(ctypes.get_last_error())


def process(exe, *, check=False):
    exe = Path(exe).absolute()
    original, signed = read_manifests(exe)
    if all(long_path_enabled(raw) for raw in original.values()):
        print('Manifesto Windows: longPathAware=true')
        return
    if check:
        raise ValueError('Executável sem longPathAware. Gere um novo build antes de criar o MSI.')
    if os.name != 'nt' or signed:
        raise ValueError('A alteração exige um executável Windows ainda não assinado.')
    # Update a temporary copy and verify before replacing the original.
    updated = {lang: enable_manifest(raw) for lang, raw in original.items()}
    fd, name = tempfile.mkstemp(prefix='.manifest-', suffix='.exe', dir=exe.parent)
    os.close(fd)
    temp = Path(name)
    try:
        shutil.copy2(exe, temp)
        _update_resources(temp, updated)
        actual, _ = read_manifests(temp)
        if actual.keys() != updated.keys() or not all(long_path_enabled(raw) for raw in actual.values()):
            raise ValueError('Verificação do manifesto gravado falhou.')
        os.replace(temp, exe)
    finally:
        temp.unlink(missing_ok=True)
    print('Manifesto Windows atualizado e verificado: longPathAware=true')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('exe', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    process(args.exe, check=args.check)


if __name__ == '__main__':
    main()
