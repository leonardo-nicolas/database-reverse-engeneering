"""CSV AI-friendly, XLSX, ODS, JSON, XML e ZIP de código-fonte.

Metadados mantidos com valores NULL, sem strings inventadas. EXPORTAÇÃO ESTRITAMENTE LOCAL.
"""
from __future__ import annotations
import base64
import csv
import hashlib
import os
import tempfile
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import zipfile
from xml.etree import ElementTree as ET
from .model import Dataset

CSV_BOM = False
MAX_EXCEL_CHARS = 32767


def safe_filename(value: str) -> str:
    safe = re.sub(r'[^\w.()\-]+','_',str(value),flags=re.UNICODE).strip('._')[:100]
    return safe or 'OBJETO'


def make_export_rows(ds: Dataset, mode: str = 'base64') -> tuple[list[str], list[dict]]:
    cols = list(ds.columns)
    rows = []
    # Base64 UTF-8 documentado para campos CodigoFonte da rotina; XML/JSON podem manter texto nativo.
    if ds.kind == 'rotinas' and mode == 'base64' and 'CodigoFonte' in cols:
        cols.remove('CodigoFonte')
        cols += ['CodigoFonteBase64', 'CodigoCharset', 'CodigoSHA256']
    for src in ds.rows:
        record = {key:src.get(key) for key in cols}
        if ds.kind == 'rotinas' and mode == 'base64':
            code=src.get('CodigoFonte')
            if code is not None:
                raw = as_text(code).encode('utf-8')
                record.update(CodigoFonteBase64=base64.b64encode(raw).decode('ascii'),
                              CodigoCharset='UTF-8',CodigoSHA256=hashlib.sha256(raw).hexdigest())
        rows.append(record)
    return cols,rows


def as_text(value) -> str:
    if value is None:
        return ''
    if isinstance(value,bytes):
        return value.decode('utf-8','replace')
    return str(value)


def csv_value(value, protect_formula=True):
    if value is None:
        return 'NULL'  # representação explícita; objeto Dataset continua armazenando None
    text = as_text(value)
    # Fórmulas injetadas por dados de origem: só neutraliza ao abrir em planilhas.
    if protect_formula and text and (text[0] in ('=', '+', '-', '@') or text[0] in ('\t','\r')):
        return "'" + text
    return text


def export_csv(ds: Dataset,path: Path,sep=',',bom=CSV_BOM,protect_formula=True,source_mode="base64"):
    cols, rows=make_export_rows(ds,mode=source_mode)
    with path.open('w',encoding='utf-8-sig' if bom else 'utf-8',newline='') as f:
        writer=csv.writer(f,delimiter=sep,quotechar='"',quoting=csv.QUOTE_ALL,lineterminator='\r\n')
        writer.writerow(cols)
        for row in rows:
            writer.writerow([csv_value(row.get(c),protect_formula) for c in cols])


def export_json(ds: Dataset,path: Path):
    cols,rows=make_export_rows(ds,mode='texto')
    blob={'formato':'Inventario-v1','tipo':ds.kind,'colunas':cols,'total':len(rows),
          'metadados':ds.metadata,'avisos':ds.warnings,'registros':rows}
    path.write_text(json.dumps(blob,ensure_ascii=False,indent=2,default=as_text),encoding='utf-8')


def export_xml(ds: Dataset,path: Path):
    cols,rows=make_export_rows(ds,mode='texto')
    root=ET.Element('Inventario',{'tipo':ds.kind,'formato':'Inventario-v1','total':str(len(rows))})
    for record in rows:
        node=ET.SubElement(root,'Registro')
        for c in cols:
            val=record.get(c)
            field=ET.SubElement(node,'Campo',{'nome':c,'nulo':str(val is None).lower()})
            if val is not None:
                field.text=as_text(val)
    tree=ET.ElementTree(root)
    try: ET.indent(tree,space='  ')
    except AttributeError: pass
    tree.write(path,encoding='utf-8',xml_declaration=True)


def spreadsheet_val(val, bool_localized: bool):
    if val is None:
        return 'NULL'
    if isinstance(val, bool):
        return ('VERDADEIRO' if val else 'FALSO') if bool_localized else val
    if isinstance(val, (int, float)):
        return val
    text = as_text(val)
    # Fórmula é neutralizada ANTES da validação do limite final.
    final = "'" + text if text and text[0] in ('=', '+', '-', '@') else text
    if len(final) > MAX_EXCEL_CHARS:
        raise ValueError('Uma célula ultrapassa 32.767 caracteres após proteção de fórmula. '
                         'Use CSV, JSON, TXT/Markdown ou fontes .sql separadas.')
    return final


def export_xlsx(ds: Dataset,path: Path,source_mode="base64"):
    import xlsxwriter
    cols,rows=make_export_rows(ds,mode=source_mode)
    if len(rows) > 1_048_575:
        raise ValueError('Excel comporta 1.048.576 linhas por guia. Use CSV/JSON para esse volume.')
    for item in rows:
        for col in cols:
            spreadsheet_val(item.get(col), bool_localized=True)
    wb=xlsxwriter.Workbook(str(path), {'constant_memory':True, 'strings_to_formulas':False, 'strings_to_urls':False})
    ws=wb.add_worksheet('Inventario')
    headers=wb.add_format({'bold':True,'font_color':'white','bg_color':'#1E344B','border':0,'text_wrap':True})
    body=wb.add_format({'text_wrap':False,'valign':'vcenter'})
    ws.freeze_panes(1,0)
    for ci,col in enumerate(cols):
        ws.write(0,ci,col,headers)
        ws.set_column(ci,ci,min(max(len(col)+3,16),35))
    for ri,row in enumerate(rows,1):
        if ri>1_048_575:
            raise ValueError('Excel comporta 1.048.576 linhas por guia. Use CSV/JSON para esse volume.')
        for ci,col in enumerate(cols):
            val=spreadsheet_val(row.get(col),bool_localized=True)
            code=ws.write(ri,ci,val,body)
            if code != 0:
                raise ValueError('A planilha recusou o conteúdo de uma célula; exportação cancelada.')
    if rows:
        ws.autofilter(0,0,len(rows),len(cols)-1)
    wb.close()


def export_ods(ds: Dataset,path: Path,source_mode="base64"):
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.table import Table,TableRow,TableCell
    from odf.text import P
    from odf.style import Style,TableCellProperties,TextProperties
    cols,rows=make_export_rows(ds,mode=source_mode)
    doc=OpenDocumentSpreadsheet()
    hdr=Style(name='Cabecalho',family='table-cell')
    hdr.addElement(TableCellProperties(backgroundcolor='#1E344B'))
    hdr.addElement(TextProperties(color='#FFFFFF',fontweight='bold'))
    doc.automaticstyles.addElement(hdr)
    table=Table(name='Inventario')
    headrow=TableRow()
    for c in cols:
        cell=TableCell(valuetype='string',stylename=hdr)
        cell.addElement(P(text=c))
        headrow.addElement(cell)
    table.addElement(headrow)
    for row in rows:
        tr=TableRow()
        for c in cols:
            val=spreadsheet_val(row.get(c),bool_localized=True)
            if isinstance(val,(float,int)) and not isinstance(val,bool):
                cell=TableCell(valuetype='float',value=float(val))
                cell.addElement(P(text=str(val)))
            else:
                cell=TableCell(valuetype='string')
                cell.addElement(P(text=as_text(val)))
            tr.addElement(cell)
        table.addElement(tr)
    doc.spreadsheet.addElement(table)
    doc.save(str(path))


def export_routines_zip(ds: Dataset,path: Path):
    if ds.kind != 'rotinas':
        raise ValueError('ZIP de fontes aceita apenas inventário de routines.')
    manifest=[]
    existing=set()
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=8) as archive:
        for row in ds.rows:
            content=row.get('CodigoFonte')
            if content is None:
                continue
            name=safe_filename(row.get('NomeObjeto') or 'SEM_NOME')
            schema=safe_filename(row.get('Schema') or 'PADRAO')
            typ=safe_filename(row.get('TipoObjeto') or 'ROTINA')
            folder=f'CodigoFonte/{typ}/{schema}'
            filename=f'{folder}/{name}.sql'
            suffix=2
            while filename in existing:
                filename=f'{folder}/{name}_{suffix}.sql'
                suffix+=1
            existing.add(filename)
            source=as_text(content).encode('utf-8')
            archive.writestr(filename,source)
            manifest.append({'Schema':row.get('Schema'),'NomeObjeto':row.get('NomeObjeto'),
                             'TipoObjeto':row.get('TipoObjeto'),'Arquivo':filename,'Charset':'UTF-8',
                             'SHA256':hashlib.sha256(source).hexdigest()})
        archive.writestr('MANIFESTO.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        archive.writestr('AVISO.txt', 'Arquivos de código-fonte extraídos exclusivamente para análise.\n'
                         'Inspecione credenciais, tokens e informações sensíveis antes de compartilhar.\n'
                         'Objetos com código indisponível não geram arquivo .sql.\n')


def export_routines_folder(ds: Dataset, path: Path | str, first_prompt: str | None = None) -> Path:
    """Exporta um .sql POR objeto, sem ZIP, com manifesto opcional e prompt inicial."""
    if ds.kind != 'rotinas':
        raise ValueError('Exportação por arquivo é exclusiva de procedures/functions/triggers.')
    target=Path(path).expanduser()
    if target.exists():
        if not target.is_dir() or any(target.iterdir()):
            raise FileExistsError('O destino já existe e não está vazio ou não é uma pasta. Escolha outro nome.')
    target.mkdir(parents=True, exist_ok=True)
    manifest=[]
    used=set()
    for row in ds.rows:
        source=row.get('CodigoFonte')
        entry={'Schema':row.get('Schema'),'NomeObjeto':row.get('NomeObjeto'),
               'TipoObjeto':row.get('TipoObjeto'),'Assinatura':row.get('Assinatura'),
               'CodigoDisponivel':source is not None, 'Arquivo':None, 'SHA256':None}
        if source is not None:
            category=safe_filename(row.get('TipoObjeto') or 'ROTINA')
            schema=safe_filename(row.get('Schema') or 'PADRAO')
            name=safe_filename(row.get('NomeObjeto') or 'SEM_NOME')
            if row.get('Assinatura'):
                suffix=hashlib.sha256(as_text(row['Assinatura']).encode('utf-8')).hexdigest()[:10]
                name=f'{name}_{suffix}'
            relative=Path(category)/schema/(name+'.sql')
            counter=2
            while relative.as_posix().casefold() in used:
                relative=Path(category)/schema/(f'{name}_{counter}.sql')
                counter+=1
            used.add(relative.as_posix().casefold())
            destination=target/relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            raw=as_text(source).encode('utf-8')
            destination.write_bytes(raw)
            entry.update(Arquivo=relative.as_posix(),SHA256=hashlib.sha256(raw).hexdigest())
        manifest.append(entry)
    (target/'MANIFESTO.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2,default=as_text),encoding='utf-8')
    if first_prompt:
        (target/'PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md').write_text(first_prompt,encoding='utf-8')
    (target/'LEIA-ME.txt').write_text(
        'Arquivos .sql separados em UTF-8. Anexe somente os arquivos necessários à IA.\n'
        'Somente a ETAPA 1 está incluída.\n'
        'Código-fonte exportado SOMENTE para análise: não executar no banco de origem.\n'
        'Reveja credenciais, tokens e segredos antes de compartilhar.\n',encoding='utf-8')
    return target


EXTS={'csv':'.csv','xlsx':'.xlsx','ods':'.ods','json':'.json','xml':'.xml','sqlzip':'.zip'}

def export_dataset(ds: Dataset, path: str | Path, fmt: str, **opts):
    """Commit atômico: erros ou truncamentos não substituem arquivos existentes."""
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if fmt not in EXTS:
        raise ValueError(f'Formato desconhecido: {fmt}')
    fd, tmp = tempfile.mkstemp(prefix='.' + safe_filename(target.stem) + '-',
                               suffix=target.suffix, dir=str(target.parent))
    os.close(fd)
    staging = Path(tmp)
    funcs = {'csv':lambda:export_csv(ds,staging,**opts),
             'xlsx':lambda:export_xlsx(ds,staging,source_mode=opts.get('source_mode','base64')),
             'ods':lambda:export_ods(ds,staging,source_mode=opts.get('source_mode','base64')),
             'json':lambda:export_json(ds,staging),
             'xml':lambda:export_xml(ds,staging),
             'sqlzip':lambda:export_routines_zip(ds,staging)}
    try:
        funcs[fmt]()
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)
    return target


def export_bundle(all_data: dict[str, Dataset], path: Path | str, first_prompt: str) -> Path:
    """Entrega única: CSV AI-friendly, manifestos, SQL-fonte e só o prompt ETAPA 1."""
    import io
    target=Path(path)
    target.parent.mkdir(parents=True,exist_ok=True)
    manifest={'formato':'Inventario-v1','dataExportacaoUTC':datetime.now(timezone.utc).isoformat(),
              'arquivos':[],'avisos':['Etapas personalizadas não incluídas.']}
    with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=8) as archive:
        for category,ds in sorted(all_data.items()):
            columns, rows=make_export_rows(ds)
            out=io.StringIO(newline='')
            writer=csv.writer(out,delimiter=',',quotechar='"',quoting=csv.QUOTE_ALL,lineterminator='\r\n')
            writer.writerow(columns)
            for row in rows:
                writer.writerow([csv_value(row.get(c),True) for c in columns])
            filename=f'Metadados/{safe_filename(category)}.csv'
            raw=out.getvalue().encode('utf-8')
            archive.writestr(filename,raw)
            manifest['arquivos'].append({'caminho':filename,'categoria':category,'registros':len(rows),
                                          'colunas':len(columns),'charset':'UTF-8','sha256':hashlib.sha256(raw).hexdigest(),
                                          'avisos':ds.warnings})
            # Arquivos fonte legíveis, tanto de rotinas como de views. Não depender de
            # Base64 do CSV para a IA; nomes repetidos recebem sufixo único.
            if category in ('rotinas', 'views'):
                unique=set()
                source_key='CodigoFonte' if category=='rotinas' else 'DefinicaoView'
                for row in ds.rows:
                    code=row.get(source_key)
                    if code is None:
                        continue
                    source_type=as_text(row.get('TipoObjeto') or ('VIEW' if category=='views' else 'ROTINA'))
                    source_name=as_text(row.get('NomeObjeto') if category=='rotinas' else row.get('Tabela'))
                    base=(f'CodigoFonte/{safe_filename(source_type)}/'
                          f'{safe_filename(row.get("Schema") or "PADRAO")}/'
                          f'{safe_filename(source_name or "SEM_NOME")}')
                    if row.get('Assinatura'):
                        base+='_'+hashlib.sha256(as_text(row['Assinatura']).encode('utf-8')).hexdigest()[:10]
                    filename=f'{base}.sql'
                    incr=1
                    while filename in unique:
                        incr+=1
                        filename=f'{base}_{incr}.sql'
                    unique.add(filename)
                    raw=as_text(code).encode('utf-8')
                    archive.writestr(filename,raw)
                    manifest['arquivos'].append({'caminho':filename,'categoria':category,
                        'objeto':source_name,'charset':'UTF-8',
                        'sha256':hashlib.sha256(raw).hexdigest(),
                        'observacao':('Em views, ¶ representa quebra de linha da definição.' if category=='views' else None)})
        archive.writestr('PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md',first_prompt.encode('utf-8'))
        archive.writestr('MANIFESTO.json',json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8'))
        archive.writestr('COMO_USAR.txt',('PRIMEIRO: envie o arquivo PROMPT_ETAPA_1_ENGENHARIA_REVERSA.md junto com estes inventários.\n'
             'SEGUNDO: após a IA entregar a engenharia reversa, gere a próxima etapa personalizada, se houver.\n'
             'CSV: UTF-8, vírgula, QUOTE_ALL. Rotinas aparecem no CSV como Base64 UTF-8 E em .sql separados; views também têm .sql legível.\n'
             'IMPORTANTE: não há linhas de dados operacionais das tabelas, apenas metadados/contagens e definições.\n'
             'AVISO: revise dados sensíveis em fontes de procedimentos e triggers antes de enviar o ZIP para serviços externos.\n').encode('utf-8'))
    return target
