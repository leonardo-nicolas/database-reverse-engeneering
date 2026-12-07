# Relatório de neutralização

O **Assistente de Engenharia Reversa** usa a identidade internacional **Database Reverse Engineering Assistant** e o identificador **DBRE**. A versão 1.2.1 usa o namespace Python `dbre`, o executável Windows `database_reverse_engineering.exe` e um instalador WiX com os mesmos vínculos de atualização da versão anterior.

## Alterações na árvore publicável

| Área | Arquivos e alterações |
| --- | --- |
| Aplicativo | `app.py`, `dbre/` e `pyproject.toml`. Namespace, entry point, metadados, mensagens de auditoria, nome do produto e convenções de backup. |
| Segurança | Os algoritmos, os identificadores do cofre e o esquema do backup v1 continuam compatíveis. `dbre/backup_format.py` e `dbre/backup_ui.py` tratam a transição de extensão. |
| Distribuição | `gerar-executavel.ps1`, `gerar-executavel.sh`, `.gitignore`, `BUILD-README.md` e `scripts/auditar_publicacao.py`. Staging de lista fechada, build isolado e verificação da saída. Os launchers continuam apontando para os scripts da raiz. |
| MSI | `gerar-instalador-msi.ps1`, `gerar-instalador-msi.bat`, `validar_fontes_msi.py`, `installer/Package.wxs`, `installer/ScopeUI.wxs`, `installer/ScopeFix.pt-BR.wxl` e `installer-assets/`. As fontes saíram da pasta de distribuições compiladas. |
| Provas do instalador | `scripts/auditar_cab_msi.py`, `scripts/inspecionar_msi.ps1` e `scripts/homologar_msi_sandbox.ps1`. Inspeção do CAB, comparação de componentes e teste em Windows descartável. |
| Prompts e exemplos | `dbre/prompts.py`, `examples/demo.sql`, `README.md` e `BACKUP_PORTATIL.md`. A etapa obrigatória é universal, os prompts pessoais permanecem no cofre e os exemplos usam dados fictícios. |
| Testes | `tests/test_identidade_dbre.py` cobre namespace, prompts, persistência, staging e inspeção do índice Git e de contêineres. Os demais testes e runners de `homologacao_local/` tiveram os imports e patches adaptados. `validar_cofre_anterior.py` reproduz a abertura de cofre anterior. `protocolos_laboratorio.py` preserva as verificações de diagnóstico com identidades sintéticas. |

## Arquivos retirados da publicação

O arquivo local separado preserva 32 entradas de primeiro nível ou subpastas selecionadas. Inclui os artefatos de distribuição antigos, evidências e exportações de inventário, a compactação anterior da árvore, exemplos binários, o contrato de integração, relatórios históricos e quatro runners dependentes de perfis reais. Também contém uma cópia das fontes anteriores usada para testar a abertura do cofre. Os nomes e valores privados permanecem no acervo local.

Os ícones e bitmaps fornecidos ao aplicativo e ao instalador foram reaproveitados. Os avisos e licenças dos componentes externos acompanham suas dependências. A licença do projeto será escolhida pelo titular dos direitos antes de eventual publicação.

Os identificadores preservados e os aliases temporários constam em [Compatibilidade legada](COMPATIBILIDADE_LEGADA.md). A [auditoria](AUDITORIA_PUBLICACAO.md) e a [matriz de homologação](HOMOLOGACAO_NEUTRALIZACAO.md) descrevem os controles e os limites da rodada.
