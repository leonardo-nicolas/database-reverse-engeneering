"""Prompts de análise estrutural e etapas personalizadas."""
from __future__ import annotations
import json
from .model import Dataset

def first_stage(all_data: dict[str, Dataset], kind: str) -> str:
    summary=[]
    for section,ds in all_data.items():
        summary.append(f'- {section}: {len(ds.rows)} registros; colunas: {", ".join(ds.columns[:35])}')
        for warning in ds.warnings:
            summary.append(f'  Aviso: {warning}')
    if not summary:
        summary=['- Nenhum relatório anexado: solicite os arquivos antes de afirmar regras.']
    dbinfo=all_data.get('banco')
    db_fields=json.dumps(dbinfo.rows[0] if dbinfo and dbinfo.rows else {},ensure_ascii=False,default=str,indent=2)
    return f'''# ETAPA 1 — ENGENHARIA REVERSA DO BANCO DE ORIGEM

Você é uma IA especialista em engenharia reversa de bancos de dados legados e modernos.
**Não desenvolva soluções de importação ou alteração nesta etapa.** Primeiro, leia e
compreenda integralmente os arquivos de inventário que acompanharem este prompt.

## Inventários disponíveis
{chr(10).join(summary)}

## Banco e parâmetros declarados
```json
{db_fields}
```

## Objetivo e método
1. Identifique o SGBD, a versão real, dialeto e restrições legadas. Não presuma suporte a recursos recentes.
2. Catalogue schemas, tabelas, colunas, tipos, tamanhos, precisão, nulidade, identity,
   defaults, colunas computadas, domínios, charsets e collations e comentários.
3. Analise índices, PKs, UNIQUEs, FKs inclusive compostas, constraints e índices de suporte.
4. Cruze views e definições com tabelas-base, identificando joins, agregações e colunas derivadas.
   Se o SQL estiver com ' ¶ ', essa sequência REPRESENTA uma quebra de linha original.
5. Analise triggers, procedures e functions, chamadas e dependências, efeitos indiretos e
   regras de negócio efetivamente presentes no código. Decodifique Base64 UTF-8 se necessário.
6. Diferencie explicitamente inferências, evidências estruturais, comentários e evidências
   de código, não invente relacionamentos nem semântica de status/exclusão lógica.
7. Informe charset padrão do banco, charset predominante nas colunas textuais e divergências,
   distinguindo charset de collation; não afirme qual é a codificação real sem amostras.
8. Use contagens EXATAS, se disponíveis, para dimensionar as tabelas. Não confunda com estatística estimada.
9. Identifique a finalidade do sistema sem presumir que seja um ERP. Catalogue entidades,
   operações e módulos relevantes ao domínio identificado, com evidências e nível de confiança.
10. Identifique parâmetros/enumerações, joins incorretos em potencial, chaves locais por contexto,
    triggers que alteram dados e rotinas com efeitos colaterais.

## Entrega requerida nesta etapa
- Mapa do banco e entidades, com tabela/campo-fonte citados.
- Grafo lógico textual de dependências e relacionamentos verificados.
- Lista das principais regras de negócio identificadas em código procedural ou views.
- Diagnóstico de charset/encoding/collations com alertas de conversão.
- Riscos técnicos e pontos PENDENTES DE VALIDAÇÃO.
- Perguntas técnicas estritamente necessárias para reduzir ambiguidades.

**Não execute escrita, DDL ou procedimentos mutáveis na origem.**
**Não inicie a elaboração de soluções posteriores enquanto a etapa 1 não estiver concluída.**
'''



def custom_stage(number, title, body):
    return f"# ETAPA {number} — {title}\n\nPré-requisito: conclua e valide as etapas anteriores.\n\n{body}"
