"""Relatorio completo em arquivo unico, legivel por IAs sem leitor de ZIP.

Modos: Markdown, texto puro ou SQL documental (inteiramente comentado,
nao executavel). Inclui APENAS prompt de engenharia reversa (etapa 1).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from pathlib import Path
import re
from typing import Mapping

from .model import Dataset, KINDS
from .exports import as_text

SELF_CONTAINED_EXTS = {'md': '.md', 'txt': '.txt', 'sql': '.sql'}
SELF_CONTAINED_DESCRIPTIONS = {
    'md': 'Markdown (.md): títulos, metadados em JSON e código SQL legível, recomendado para IAs.',
    'txt': 'Texto (.txt): máxima compatibilidade com leitores simples e IAs sem suporte a ZIP.',
    'sql': 'SQL documental (.sql): tudo comentado com --; serve para análise, NÃO para execução no banco.',
}


def _json_dumps(value: object, *, indent: int | None = 2) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=str, allow_nan=False)


def _fence(content: str, language: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r'`+', content)), default=0)
    fence = '`' * max(3, longest + 1)
    return f'{fence}{language}\n{content}\n{fence}\n'


CODE_FIELDS = ('CodigoFonte', 'DefinicaoView', 'DefinicaoSQL',
               'ExpressaoComputada', 'DefinicaoTabela')


def _document_record(row: dict, cols: list[str]) -> tuple[dict, list[tuple[str, str]]]:
    """Mantém TODO o metadado e o código textual integral, sem truncar ou usar Base64.

    O CSV legado pode conter só CodigoFonteBase64. Nesse caso, a recuperação
    é explícita e o SHA256, se informado, precisa bater para não mascarar perdas.
    """
    columns = list(dict.fromkeys([*cols, *row.keys()]))
    meta = {col: row.get(col) for col in columns if col not in CODE_FIELDS
            and col not in ('CodigoFonteBase64', 'CodigoCharset', 'CodigoSHA256')}
    scripts = [(name, as_text(row[name])) for name in CODE_FIELDS
               if name in row and row[name] is not None]
    if not any(name == 'CodigoFonte' for name, _ in scripts) and row.get('CodigoFonteBase64'):
        try:
            decoded = base64.b64decode(row['CodigoFonteBase64'], validate=True)
            source = decoded.decode('utf-8', errors='strict')
        except (ValueError, UnicodeError) as exc:
            raise ValueError('CodigoFonteBase64 inválido; conteúdo não foi exportado.') from exc
        digest = hashlib.sha256(decoded).hexdigest()
        if row.get('CodigoSHA256') and str(row['CodigoSHA256']).lower() != digest:
            raise ValueError('SHA256 do código-fonte não confere. Exportação cancelada para evitar perda.')
        scripts.insert(0, ('CodigoFonte', source))
    for name in CODE_FIELDS:
        if name in row and row[name] is None:
            meta[name] = None  # ausência explícita: jamais inventar definição criptografada
    return meta, scripts


def _visible_columns(cols: list[str]) -> list[str]:
    """No documento único, o contrato é TEXTO e não Base64.

    A listagem de colunas também precisa refletir isso; listar o campo Base64
    na introdução induz a IA a procurar um dado codificado que já foi decodificado.
    """
    result=[]
    for col in cols:
        if col in ('CodigoSHA256', 'CodigoCharset'):
            continue
        label='CodigoFonte' if col=='CodigoFonteBase64' else col
        if label not in result:
            result.append(label)
    return result


def _source_note(section: str, row: dict, scripts: list[tuple[str,str]]) -> str | None:
    if section not in ('views', 'rotinas'):
        return None
    field = 'DefinicaoView' if section == 'views' else 'CodigoFonte'
    if any(name == field for name, _ in scripts):
        return None
    # Definição em linha de coluna de view não se repete; a primeira tem a fonte.
    if section == 'views' and row.get('OrdemColuna') not in (None, 1):
        return None
    return f'{field}: indisponível ou não exposto pelo driver/permissões da origem.'


def _render_text(f, datasets: Mapping[str, Dataset], first_prompt: str, db_kind: str) -> None:
    f.write('INVENTARIO SELF-CONTAINED PARA ENGENHARIA REVERSA\n')
    f.write('CODIFICACAO: UTF-8 | FORMATO: TEXTO | SEM ARQUIVOS EXTERNOS\n')
    f.write('AVISO: ANALISE DOCUMENTAL. NAO EXECUTE CODIGOS DE PROCEDURES/TRIGGERS/DDL NA ORIGEM.\n')
    f.write('Etapas personalizadas nao incluidas.\n')
    f.write('Revise dados sensiveis no codigo-fonte antes de compartilhar com serviços externos.\n')
    f.write('SEM DADOS OPERACIONAIS: somente metadados e definicoes, nenhum SELECT de registros comerciais.\n')
    f.write('Em definicoes de VIEW, o separador ¶ representa uma quebra de linha original.\n\n')
    f.write('========== PROMPT - ETAPA 1 ==========\n')
    f.write(first_prompt.strip() + '\n\n')
    for section, ds in datasets.items():
        f.write(f'========== INVENTARIO {section.upper()} | {KINDS.get(section, section)} ==========\n')
        f.write(f'SGBD: {db_kind}\nREGISTROS: {len(ds.rows)}\nCOLUNAS: {_json_dumps(_visible_columns(ds.columns), indent=None)}\n')
        f.write('METADADOS: ' + _json_dumps(ds.metadata) + '\n')
        if ds.warnings:
            f.write('AVISOS: ' + _json_dumps(ds.warnings) + '\n')
        for number, row in enumerate(ds.rows, 1):
            metadata, scripts = _document_record(row, ds.columns)
            note = _source_note(section, row, scripts)
            f.write(f'\n----- REGISTRO {number}/{len(ds.rows)} -----\n')
            f.write(_json_dumps(metadata) + '\n')
            if note:
                f.write('AVISO: ' + note + '\n')
            for key, source in scripts:
                digest = hashlib.sha256(source.encode('utf-8')).hexdigest()
                f.write(f'INICIO {key} | UTF-8 | SHA256={digest}\n')
                f.write(source + '\n')
                f.write(f'FIM {key}\n')
        f.write('\n')


def _render_markdown(f, datasets: Mapping[str, Dataset], first_prompt: str, db_kind: str) -> None:
    f.write('# Inventário self-contained para engenharia reversa\n\n')
    f.write('**Arquivo independente:** todo o conteúdo está neste documento, sem ZIP, anexos ou Base64.  \n')
    f.write('**Escopo:** somente inventários estruturais, contagens e definições SQL; sem dados operacionais das tabelas.  \n')
    f.write('**Views:** quando presente, ` ¶ ` representa uma quebra de linha da definição original.  \n')
    f.write(f'**SGBD:** `{db_kind}` · **Encoding:** UTF-8 · **Objetivo:** análise somente leitura.\n\n')
    f.write('> ⚠️ Código-fonte é evidência para análise, não autorização de execução. '
            'Revise credenciais e outros segredos antes de enviar a serviços externos. '
            'Etapas personalizadas não incluídas.\n\n')
    f.write('## Prompt prioritário — Etapa 1: engenharia reversa\n\n')
    f.write(first_prompt.strip() + '\n\n')
    for section, ds in datasets.items():
        f.write(f'## Inventário: {KINDS.get(section, section)} (`{section}`)\n\n')
        f.write(f'- **Total de registros:** {len(ds.rows)}\n')
        f.write(f'- **Colunas disponíveis:** {", ".join(f"`{c}`" for c in _visible_columns(ds.columns))}\n')
        if ds.metadata:
            f.write('- **Metadados de captura:**\n\n' + _fence(_json_dumps(ds.metadata), 'json') + '\n')
        if ds.warnings:
            f.write('### Avisos\n\n' + '\n'.join(f'- {w}' for w in ds.warnings) + '\n\n')
        for number, row in enumerate(ds.rows, 1):
            metadata, scripts = _document_record(row, ds.columns)
            note = _source_note(section, row, scripts)
            name = row.get('NomeObjeto') or row.get('Tabela') or row.get('Coluna') or ''
            f.write(f'### Registro {number}/{len(ds.rows)}{f" — {name}" if name else ""}\n\n')
            f.write(_fence(_json_dumps(metadata), 'json') + '\n')
            if note:
                f.write('> ⚠️ ' + note + '\n\n')
            for key, source in scripts:
                digest=hashlib.sha256(source.encode('utf-8')).hexdigest()
                f.write(f'**{key}** · UTF-8 · SHA256: `{digest}`\n\n')
                f.write(_fence(source, 'sql') + '\n')


def _render_sql_document(f, datasets: Mapping[str, Dataset], first_prompt: str, db_kind: str) -> None:
    """Comenta TODAS as linhas: seguro mesmo com codigo contendo terminador */."""
    def comment(text: str, prefix: str = '-- ') -> None:
        for line in text.splitlines():
            f.write(prefix + line + '\n')
    comment('INVENTARIO PARA IA | ARQUIVO SQL DOCUMENTAL; NAO EXECUTAR')
    comment('Todo o conteudo esta comentado para impedir execucao acidental.')
    comment('UTF-8 | SGBD: ' + db_kind)
    comment('Apenas metadados, contagens e fontes SQL; SEM dados operacionais das tabelas.')
    comment('Em views, o separador ¶ representa uma quebra de linha original.')
    comment('Etapas posteriores sao opcionais e personalizadas.')
    comment('Antes de enviar à IA, verificar segredos no codigo das rotinas.')
    comment('')
    comment('============== PROMPT ETAPA 1 - ENGENHARIA REVERSA ==============')
    comment(first_prompt.rstrip())
    for section, ds in datasets.items():
        comment('')
        comment(f'============== INVENTARIO {section.upper()} | {KINDS.get(section, section)} ==============')
        comment(f'TOTAL: {len(ds.rows)} | COLUNAS: {_json_dumps(_visible_columns(ds.columns), indent=None)}')
        comment('METADADOS: ' + _json_dumps(ds.metadata, indent=None))
        for w in ds.warnings:
            comment('AVISO: ' + w)
        for number, row in enumerate(ds.rows, 1):
            metadata, scripts = _document_record(row, ds.columns)
            note = _source_note(section, row, scripts)
            comment(f'-- REGISTRO {number}/{len(ds.rows)} --')
            comment(_json_dumps(metadata))
            if note:
                comment('AVISO: ' + note)
            for key, source in scripts:
                digest=hashlib.sha256(source.encode('utf-8')).hexdigest()
                comment(f'INICIO {key} | UTF-8 | SHA256={digest}')
                comment(source, '--| ')
                comment(f'FIM {key}')


def export_self_contained(
    all_data: Mapping[str, Dataset], path: Path | str, fmt: str,
    first_prompt: str, db_kind: str,
) -> Path:
    if fmt not in SELF_CONTAINED_EXTS:
        raise ValueError('Self-contained aceita apenas TXT, SQL ou Markdown.')
    if not all_data:
        raise ValueError('Carregue pelo menos um inventário antes de exportar.')
    target = Path(path).expanduser()
    if target.suffix.lower() != SELF_CONTAINED_EXTS[fmt]:
        raise ValueError('Extensão incompatível com o formato self-contained.')
    target.parent.mkdir(parents=True, exist_ok=True)
    # Escrita atômica: exportação com erro/arquivo fonte inválido NÃO deixa
    # relatório parcial parecendo completo; substitui o destino apenas após terminar.
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         dir=target.parent, prefix='.reverse-selfcontained-',
                                         suffix='.tmp', delete=False) as output:
            tmp_path=Path(output.name)
            if fmt == 'txt':
                _render_text(output, all_data, first_prompt, db_kind)
            elif fmt == 'sql':
                _render_sql_document(output, all_data, first_prompt, db_kind)
            else:
                _render_markdown(output, all_data, first_prompt, db_kind)
        os.replace(tmp_path, target)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return target
