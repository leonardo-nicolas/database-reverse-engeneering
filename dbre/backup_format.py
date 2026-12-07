"""Contrato e validação do formato de backup portátil, sem acesso ao cofre."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from html import unescape
import ipaddress
import json
import re
import unicodedata

PRODUCT = 'assistente-engenharia-reversa/backup-portatil'
VERSION = 1
EXTENSION = 'dbrebackup'
IMPORT_EXTENSIONS = (EXTENSION, 'sdrebackup')  # Extensão de arquivos portáteis v1 já publicados.
MAX_BYTES = 4 * 1024 * 1024
MAX_PROMPTS = 200
MAX_TITLE = 200
MAX_BODY = 16_000
MAX_DEPTH = 5

# A introdução de uma opção na interface não a torna publicável automaticamente.
PREFERENCES = {
    'theme': ('dark', 'light'),
    'grid_page_size': (10, 25, 30, 50, 100, 200, 500),
    'engine': ('sqlite', 'sqlserver', 'oracle', 'firebird25', 'firebird3',
               'mysql', 'mariadb', 'postgresql', 'db2'),
}
ODBC_DRIVERS = ('ODBC Driver 17 for SQL Server', 'ODBC Driver 18 for SQL Server')

MESSAGES = {
    'CANCELADO': 'Operação cancelada.',
    'COFRE_INDISPONIVEL': 'Abra um cofre autenticado e gravável para usar o backup.',
    'FORMATO': 'Arquivo de backup inválido ou com campos não permitidos.',
    'VERSAO': 'Produto ou versão de backup incompatível.',
    'LIMITE': 'O arquivo ou a seleção excede os limites do backup.',
    'INTEGRIDADE': 'A verificação de integridade do arquivo falhou.',
    'TEXTO': 'O título ou o corpo não atende aos limites de texto portátil.',
    'SENSIVEL': 'Há sinais de credenciais, endereços explícitos ou referências externas bloqueadas no texto.',
    'REVISAO': 'Há padrões ambíguos no texto. Revise e autorize individualmente este prompt se for público.',
    'AMBIGUO': 'Há mais de um prompt selecionado com o mesmo título e corpos diferentes.',
    'VAZIO': 'Selecione pelo menos um item público.',
    'SELECAO': 'A seleção contém uma opção inválida.',
    'PLANO_DESATUALIZADO': 'O cofre mudou desde a análise. Analise o arquivo novamente.',
    'LIMITE_LOCAL': 'As sugestões de ODBC atingiriam o limite local. Revise a seleção.',
    'NOME_ARQUIVO': 'Use um nome de arquivo válido, sem pasta ou caminho.',
    'ARQUIVO_EXISTENTE': 'Já existe um arquivo com esse nome. Escolha outro nome.',
    'ARQUIVO': 'Não foi possível ler ou publicar o arquivo selecionado.',
    'PERMISSAO': 'A operação foi recusada por falta de permissão.',
    'ESPACO': 'Espaço insuficiente para concluir a operação.',
    'PERSISTENCIA': 'A operação no cofre foi interrompida.',
}


class BackupError(ValueError):
    """Códigos fixos. Não transporta valores, caminhos ou mensagens de drivers."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(MESSAGES[code])


@dataclass(frozen=True, repr=False)
class PublicPrompt:
    title: str
    body: str


@dataclass(frozen=True, repr=False)
class BackupData:
    preferences: tuple[tuple[str, str | int], ...] = ()
    odbc_drivers: tuple[str, ...] = ()
    prompts: tuple[PublicPrompt, ...] = ()

    def payload(self) -> dict:
        return {'preferences': dict(self.preferences), 'odbc_drivers': list(self.odbc_drivers),
                'prompts': [{'title': item.title, 'body': item.body} for item in self.prompts]}


def valid_preference(name, value) -> bool:
    allowed = PREFERENCES.get(name)
    return allowed is not None and type(value) is type(allowed[0]) and value in allowed


def prompt_key(title: str) -> str:
    return unicodedata.normalize('NFC', title.replace('\r\n', '\n').strip().casefold())


def prompt_body(body: str) -> str:
    return unicodedata.normalize('NFC', body.replace('\r\n', '\n'))


# Sinais ambíguos exigem revisão; credenciais e referências externas de maior confiança continuam bloqueadas.
_SENSITIVE = re.compile(
    r'-----\s*(?:begin|end)\b|\b(?:openssh|putty-user-key-file-\d|known_hosts)\b'
    r'|(?:^|\s)(?:ssh-(?:rsa|dss|ed25519)|ecdsa-sha2-|sk-(?:ssh|ecdsa)-)'
    r'|\|[12]\|[a-z0-9+/=]+\||\b(?:sha256|md5):[a-z0-9+/:=]{12,}'
    r'|(?<!\w)enc(?:json)?:|\bgAAAAA|\beyj[a-z0-9_-]{8,}\.'
    r'|\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-(?:proj-)?[a-z0-9]{12,}|akia[a-z0-9]{16}\b)'
    r'|(?<![a-z0-9+_/-])[a-z0-9+_/-]{32,}={0,2}(?![a-z0-9+_/-])'
    r'|\b(?:senha|password|passwd|passphrase|(?:(?:access|refresh|auth)[-_ ])?token'
    r'|cookie|(?:client[-_ ])?secret|segredo|api[-_ ]?key'
    r'|authorization|credencial|private[-_ ]?key|public[-_ ]?key|user(?:name)?|usuário|uid|pwd'
    r'|host(?:name)?|server|database|dbname|service_name|schema|dsn|connect[-_ ]?string)'
    r'["\x27\x60*]*\s*[:=]'
    r'|\b(?:identified\s+by|set\s+password|bearer\s+[a-z0-9._+/=-]+)\b'
    r'|://|\b(?:mailto|file|data|javascript|vbscript|www)[:.]'
    r'|\b(?:[\w-]+\.)+[^\W\d_][\w-]+(?=\W|$)|\b(?:\d{1,3}\.){3}\d{1,3}\b'
    r'|\b(?:localhost|[a-z0-9-]+\.(?:local|internal|lan|corp|intranet))\b'
    r'|\b(?:[a-f0-9]{2}:){7,}[a-f0-9]{2}\b'
    r'|[\w.~%+-]+@[\w.-]+|[a-z]:[\\/]|\\{2}|(?:^|[\s(\x22\x27\x60])[~/][\w.~]'
    r'|(?<![\w.~%-])[\w.~%-]+[/\\][\w.~%-]+|\][ \t]*(?:\r?\n[ \t]*)?\('
    r'|^[ \t]{0,3}\[[^\r\n\]]+\]:|<\s*[/!?a-z]',
    re.IGNORECASE | re.MULTILINE,
)
_HARD_SENSITIVE = re.compile(
    r'-----\s*(?:begin|end)\b|\b(?:openssh|putty-user-key-file-\d|known_hosts)\b'
    r'|(?:^|\s)(?:ssh-(?:rsa|dss|ed25519)|ecdsa-sha2-|sk-(?:ssh|ecdsa)-)'
    r'|\|[12]\|[a-z0-9+/=]+\||\b(?:sha256|md5):[a-z0-9+/:=]{12,}'
    r'|(?<!\w)enc(?:json)?:|\bgAAAAA|\beyj[a-z0-9_-]{8,}\.'
    r'|\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-(?:proj-)?[a-z0-9]{12,}|akia[a-z0-9]{16}\b)'

    r'|\b(?:senha|password|passwd|passphrase|(?:(?:access|refresh|auth)[-_ ])?token'
    r'|cookie|(?:client[-_ ])?secret|segredo|api[-_ ]?key'
    r'|authorization|credencial|private[-_ ]?key|public[-_ ]?key|user(?:name)?|usuário|uid|pwd'
    r'|host(?:name)?|server|service_name|dsn|connect[-_ ]?string)'
    r'["\x27\x60*]*\s*[:=]'
    r'|\b(?:identified\s+by|set\s+password|bearer\s+[a-z0-9._+/=-]+)\b'
    r'|://|\b(?:mailto|file|data|javascript|vbscript|www)[:.]'
    r'|\b(?:\d{1,3}\.){3}\d{1,3}\b'
    r'|\b(?:localhost|[a-z0-9-]+\.(?:local|internal|lan|corp|intranet))\b'
    r'|\b(?:[a-f0-9]{2}:){7,}[a-f0-9]{2}\b'
    r'|[\w.~%+-]+@[\w.-]+|[a-z]:[\\/]|\\{2}|(?:^|[\s(\x22\x27\x60])[~/][\w.~]'
    r'|(?<![\w.~%-])[\w.~%-]+[/\\][\w.~%-]+|\][ \t]*(?:\r?\n[ \t]*)?\('
    r'|^[ \t]{0,3}\[[^\r\n\]]+\]:|<\s*(?:[!?]|/?(?:img|script|iframe|object|embed|link|style|svg|video|audio|source|form|input)\b)',
    re.IGNORECASE | re.MULTILINE,
)
_IPV6 = re.compile(r'(?<![\w:])[a-f0-9:]*:[a-f0-9:]+(?![\w:])', re.IGNORECASE)


def validate_prompt(title, body, *, allow_review=False) -> PublicPrompt:
    for value, bound in ((title, MAX_TITLE), (body, MAX_BODY)):
        if (type(value) is not str or len(value) > bound or '\r' in value.replace('\r\n', '')
                or any(unicodedata.category(ch).startswith('C') and ch not in '\r\n\t\u200d'
                       for ch in value)):
            raise BackupError('TEXTO')
    if not prompt_key(title):
        raise BackupError('TEXTO')
    needs_review = False
    for value in (title, body, title + '\n' + body):
        candidate = unicodedata.normalize('NFKC', unescape(value)).replace('\u200d', '')
        if _HARD_SENSITIVE.search(candidate):
            raise BackupError('SENSIVEL')
        needs_review = needs_review or bool(_SENSITIVE.search(candidate))
        for match in _IPV6.finditer(candidate):
            try:
                ipaddress.IPv6Address(match.group())
            except ValueError:
                continue
            raise BackupError('SENSIVEL')
    if needs_review and not allow_review:
        raise BackupError('REVISAO')
    return PublicPrompt(title, body)


def validate_payload(value, *, approved_reviews=(), allow_review=False) -> BackupData:
    if type(value) is not dict or value.keys() != {'preferences', 'odbc_drivers', 'prompts'}:
        raise BackupError('FORMATO')
    preferences, drivers, prompts = (value[key] for key in ('preferences', 'odbc_drivers', 'prompts'))
    if (type(preferences) is not dict or type(drivers) is not list or type(prompts) is not list
            or any(not valid_preference(name, item) for name, item in preferences.items())
            or any(type(item) is not str or item not in ODBC_DRIVERS for item in drivers)):
        raise BackupError('FORMATO')
    if len(prompts) > MAX_PROMPTS or len(drivers) > len(ODBC_DRIVERS):
        raise BackupError('LIMITE')

    authorized = frozenset(approved_reviews)
    unique = {}
    for item in prompts:
        if type(item) is not dict or item.keys() != {'title', 'body'}:
            raise BackupError('FORMATO')
        prompt = validate_prompt(item['title'], item['body'], allow_review=True)
        if not allow_review and prompt not in authorized:
            validate_prompt(prompt.title, prompt.body)
        key = prompt_key(prompt.title)
        previous = unique.get(key)
        if previous is not None and prompt_body(previous.body) != prompt_body(prompt.body):
            raise BackupError('AMBIGUO')
        unique.setdefault(key, prompt)
    return BackupData(tuple(sorted(preferences.items())), tuple(dict.fromkeys(drivers)), tuple(unique.values()))


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def _unique_fields(pairs) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise BackupError('FORMATO')
    return result


def _reject_number(_):
    raise BackupError('FORMATO')


def _bounded_int(value: str) -> int:
    if len(value) > 6:
        raise BackupError('FORMATO')
    return int(value)


def _check_depth(text: str) -> None:
    quoted = escaped = False
    depth = 0
    for ch in text:
        if quoted:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in '[{':
            depth += 1
            if depth > MAX_DEPTH:
                raise BackupError('LIMITE')
        elif ch in ']}':
            depth -= 1
            if depth < 0:
                raise BackupError('FORMATO')


def encode_backup(data: BackupData, *, approved_reviews=()) -> tuple[bytes, BackupData]:
    clean = validate_payload(data.payload(), approved_reviews=approved_reviews)
    if not (clean.preferences or clean.odbc_drivers or clean.prompts):
        raise BackupError('VAZIO')
    document = {'format': PRODUCT, 'version': VERSION, 'data': clean.payload()}
    document['sha256'] = hashlib.sha256(_json_bytes(document)).hexdigest()
    content = _json_bytes(document) + b'\n'
    if len(content) > MAX_BYTES:
        raise BackupError('LIMITE')
    return content, clean


def decode_backup(content: bytes) -> BackupData:
    if len(content) > MAX_BYTES:
        raise BackupError('LIMITE')
    try:
        text = content.decode('utf-8')
        _check_depth(text)
        document = json.loads(text, object_pairs_hook=_unique_fields, parse_int=_bounded_int,
                              parse_float=_reject_number, parse_constant=_reject_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise BackupError('FORMATO') from None
    if type(document) is not dict or document.keys() != {'format', 'version', 'data', 'sha256'}:
        raise BackupError('FORMATO')
    if document['format'] != PRODUCT or type(document['version']) is not int or document['version'] != VERSION:
        raise BackupError('VERSAO')
    checksum = document.pop('sha256')
    if type(checksum) is not str or not re.fullmatch('[0-9a-f]{64}', checksum):
        raise BackupError('INTEGRIDADE')
    # Valida antes de serializar novamente, inclusive para rejeitar surrogates isolados.
    # The file carries no trusted consent; the destination reviews each prompt locally.
    data = validate_payload(document['data'], allow_review=True)
    if hashlib.sha256(_json_bytes(document)).hexdigest() != checksum:
        raise BackupError('INTEGRIDADE')
    if not (data.preferences or data.odbc_drivers or data.prompts):
        raise BackupError('VAZIO')
    return data
