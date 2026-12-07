"""Authorize distribution only for an artifact explicitly approved by SHA-256."""
import argparse
import hashlib
import json
from pathlib import Path


def verify(decision, artifact, version):
    if decision.get('versao') != version or decision.get('decisao') != 'APROVADO':
        return False
    if any(row.get('situacao') not in ('APROVADO', 'NÃO APLICÁVEL')
           for row in decision.get('obrigacoes', [])):
        return False
    approved = decision.get('artefatos_aprovados', {})
    if not approved.get(artifact.name):
        return False
    with artifact.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == approved[artifact.name]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('artifact', type=Path)
    args = parser.parse_args()
    policy = Path(__file__).resolve().parents[1] / 'docs' / 'inventarios' / 'redistribuicao-1.3.0.json'
    try:
        decision = json.loads(policy.read_text(encoding='utf-8'))
        approved = verify(decision, args.artifact, args.version)
    except (OSError, ValueError, TypeError):
        approved = False
    print('Redistribuição autorizada para este SHA-256.' if approved else
          'Redistribuição bloqueada. Consulte a matriz de licenciamento do DBRE.')
    return 0 if approved else 2


if __name__ == '__main__':
    raise SystemExit(main())
