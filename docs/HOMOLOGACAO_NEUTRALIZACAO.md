# Homologação da neutralização

Rodada executada em 6 de dezembro de 2026 no Windows x64, com CPython 3.14, Flet 1.1.4 e WiX 7.0.1. O cofre de uso cotidiano, as credenciais pessoais e ambientes de produção ficaram fora dos testes. A licença do projeto continua pendente. Para exercitar a variante licenciada do instalador foi usado texto sintético.

## Matriz de verificação

| Item | Resultado | Evidência e alcance |
| --- | --- | --- |
| 1. Novo namespace | APROVADO | Imports reais de `dbre`, entry point e suite automatizada. |
| 2. Identidade da árvore publicável | APROVADO | Auditoria do fonte e do índice Git com as exceções documentadas. |
| 3. Prompts incorporados | APROVADO | Leitura do prompt obrigatório e teste de conteúdo. Contratos de integração anteriores ficaram no acervo local. |
| 4. Inicialização | APROVADO | Boot do executável Windows em perfil descartável e testes automatizados de sucesso e falha. |
| 5. Splash | APROVADO em teste automatizado | A ordem da primeira renderização, as atualizações, o tratamento de falha e a retirada da splash foram verificados com componentes Flet. |
| 6. Abertura de cofre anterior | APROVADO | A versão anterior criou um cofre com SQLCipher real. DBRE abriu o mesmo arquivo usando o Credential Manager. |
| 7. Chave-mestra | APROVADO | Igualdade comprovada em memória. O banco e o `.keycheck` conservaram os hashes SHA-256. |
| 8. Credencial de banco | APROVADO | Recuperação autenticada por Fernet no cofre anterior e igualdade com o valor sintético. |
| 9. Credencial SSH | APROVADO | Recuperação da passphrase sintética e preservação do payload. |
| 10. Credencial de proxy | APROVADO | Recuperação da senha sintética e preservação do payload criptografado. |
| 11. Prompts personalizados | APROVADO | Conteúdo persistido com o pacote anterior lido pelo novo. |
| 12. Preferências | APROVADO | Tema, tamanho da grade e inventário persistido lidos pelo novo pacote. |
| 13. Backup portátil | APROVADO | 11 testes na execução específica com o backend nativo habilitado. Arquivo v1 original lido depois da troca de extensão. |
| 14. Restauração idempotente | APROVADO | Restaurações do backup anterior aplicaram 1, 0 e 0 itens. A suite também verificou rollback e preservação de credenciais. |
| 15. Clientes nativos | APROVADO no escopo executado | 13 verificações reais de ambiente, carga de DLLs, arquitetura e diagnóstico de caminhos ausentes. |
| 16. Conexões salvas | APROVADO | Cinco cenários locais de gerência de históricos, além das regressões de identidade de banco, SSH e proxy. |
| 17. Exportação de inventários | APROVADO | Exportações reais a partir de SQLite sintético, incluindo Unicode, textos extensos e formatos compactados. |
| 18. SGBDs existentes | APROVADO no laboratório, BLOQUEADO ou NÃO TESTADO nos demais cenários | SQLite e LocalDB foram exercitados. Os bloqueios de ODBC estão detalhados abaixo. Outros conectores foram exercitados por testes automatizados onde havia casos específicos. |
| 19. Compilação Flet | APROVADO no Windows, NÃO EXECUTADO no Linux e macOS | Build real com metadados PE `CompanyName=DBRE`, versão 1.2.1 e `OriginalFilename=database_reverse_engineering.exe`. Foram verificados sintaxe POSIX e layout sintético de bundle macOS. |
| 20. MSI com o novo executável | APROVADO | Tabelas do produto, atalhos de ambos os escopos, CAB incorporado e entrada `MainExe` verificados. |
| 21. MSI com licença | APROVADO | WiX, ICE e conferência do CAB com texto sintético. A instalação silenciosa recusou o pacote com código 1603 sem aceite e instalou e removeu o pacote quando houve aceite explícito. |
| 22. MSI sem licença | APROVADO | WiX, validação ICE independente e conferência de 2.918 arquivos extraídos do CAB. |
| 23. Instalação individual sem administrador | APROVADO | Instalação real no Windows Sandbox com conta padrão. Executável em LocalAppData, registro confirmado pela API do Windows Installer e boot com cofre descartável. |
| 24. Instalação global com administrador | APROVADO | Instalação real em Program Files no Windows Sandbox. Registro global, boot do executável e criação de cofre confirmados. |
| 25. Atualização da instalação anterior | APROVADO nos dois escopos | A versão 1.2.1 substituiu a 1.2.0 no escopo original. Os testes verificaram a remoção do executável e do registro anteriores e a presença de um único atalho válido no Menu Iniciar e na área de trabalho. |
| 26. Desinstalação preservando cofre | APROVADO nos dois escopos | Os hashes de `config.db` e `.keycheck` permaneceram iguais após as desinstalações, inclusive depois da atualização. |
| 27. Arquivos distribuídos | APROVADO | Auditoria real de 3.271 arquivos do Flet, incluindo dois contêineres, e comparação do CAB do MSI. |
| 28. Conteúdo privado no payload | APROVADO no escopo do scanner | Zero erros ou alertas no payload Windows final. A origem dos recursos próprios faz parte da revisão. |
| 29. Formatos persistidos anteriores | APROVADO | Cofre e verificador preservados byte a byte. Histórico, inventário, preferências, prompts e backup v1 reutilizados. |
| 30. Regressões de interface e segurança | APROVADO | Suite principal e runner de regressões. A proteção D03 rejeitou chave incompatível com SQLCipher real. |

## Resultados dos runners

| Execução | Aprovados | Falharam | Bloqueados | Não testados |
| --- | ---: | ---: | ---: | ---: |
| Testes em `tests/` | 178 | 0 | 0 | 0 |
| `homologacao_local.test_regressoes` | 18 | 0 | 0 | 0 |
| Backup com cofre nativo, segunda execução dos testes específicos | 11 | 0 | 0 | 0 |
| Cofre nativo | 25 | 0 | 0 | 0 |
| Offline | 28 | 0 | 0 | 1 |
| Históricos salvos | 5 | 0 | 0 | 0 |
| Bibliotecas | 13 | 0 | 0 | 0 |
| LocalDB/ODBC | 20 | 0 | 4 | 1 |

No LocalDB, as três tentativas ODBC bloqueadas abrangeram o driver 17 com alias e pipe explícito e o driver 18 com pipe explícito. O caminho `mssql-python` por pipe via aplicativo foi o quarto bloqueio. Os quatro caminhos devolveram SQLSTATE `08001`, código nativo `20`. SQL Server 2008 R2 ficou não testado. O cenário offline E17 ficou não testado porque o produto ainda não tem expiração temporal de históricos.

O runner do cofre aprovou 17 cenários reais e oito mistos, com falhas injetadas ou partes em memória. O runner offline aprovou 16 cenários reais, 11 mistos com callbacks e cofre nativo e um com erro de driver injetado. LocalDB aprovou 18 cenários reais e dois simulados. Os testes de interface são complementares à abertura real do executável no convidado. A suite principal registrou avisos de recursos de fixtures SQLite e terminou com êxito.

As validações ICE permaneceram ativas. A primeira compilação revelou erros nas tabelas administrativas e de atalhos. As correções ajustaram as sequências, as chaves efetivas e os destinos dos atalhos. A linguagem neutra declarada para fontes gráficas carregadas pelo aplicativo gera WIX1101 no binder. Os avisos continuam disponíveis nos logs, e os pacotes passaram pela execução independente de ICE.

O Windows Sandbox registrou sete etapas aprovadas na conta padrão e seis na conta administrativa. A homologação interativa dos diálogos, da barra de progresso e dos checkboxes de conclusão do MSI ficou **NÃO EXECUTADA**. As fontes, as tabelas e os controles foram verificados de forma estática. Os ensaios de instalação e desinstalação usaram o Windows Installer real em modo silencioso.

## Artefatos Windows x64

| Artefato | SHA-256 |
| --- | --- |
| `database_reverse_engineering.exe` | `be82f9ac6aa8a6c421bc4312dfadebd1f5b74516d9fbb6d19717fbec6f0805aa` |
| `database_reverse_engineering-1.2.1-win-x64.msi` sem licença | `82d2d9775797b69633799238d83330ca22247648d5ca77c1ef422c0bd64c2d21` |
| `database_reverse_engineering-1.2.1-win-x64.msi` com licença sintética | `41dd26273875355c0ba6ea2e3b9b3c115bad84f51fed39c4190c85826057fc0c` |

Os oito arquivos de branding do instalador têm os mesmos hashes da versão anterior. A verificação do CAB comparou 2.918 arquivos por variante. O aviso legal compactado do Flutter e os certificados públicos das bibliotecas externas foram preservados. O wheel local `dbre-1.2.1-py3-none-any.whl` foi compilado sem rede e verificado quanto ao entry point, aos recursos e ao conteúdo do contêiner.

Um build WiX adicional com payload mínimo comprovou a separação dos artefatos. A versão de teste foi gerada com ICE ativo, teve o CAB conferido e foi guardada no acervo local. A saída distribuível continha somente o MSI e seu SHA-256.

## Reprodução

```powershell
$pythonQA = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
& $pythonQA -B -m unittest discover -s tests -v
& $pythonQA -B -m unittest -v homologacao_local.test_regressoes
& $pythonQA -B -m homologacao_local.validar_cofre_nativo
& $pythonQA -B -m homologacao_local.validar_cofre_anterior '<pasta-do-pacote-anterior>'
& $pythonQA -B -m homologacao_local.validar_offline
& $pythonQA -B -m homologacao_local.validar_historicos_salvos
& $pythonQA -B -m homologacao_local.validar_bibliotecas
& $pythonQA -B -m homologacao_local.validar_localdb_odbc
$env:DBRE_BACKUP_TESTAR_COFRE_NATIVO = '1'
& $pythonQA -B -m unittest discover -s tests -p test_portable_backup.py -v
Remove-Item Env:DBRE_BACKUP_TESTAR_COFRE_NATIVO
& $pythonQA -B -I scripts/auditar_publicacao.py
& $pythonQA -B -I validar_fontes_msi.py
.\gerar-executavel.ps1 -ReuseVenv -NoEmoji
.\gerar-instalador-msi.ps1 -BuildDir '<pasta-do-build>' -Version '1.2.1' -NoPause
.\gerar-instalador-msi.ps1 -BuildDir '<pasta-do-build>' -Version '1.2.1' -LicenseFile '<licenca-sintetica.txt>' -NoPause
.\scripts\inspecionar_msi.ps1 -Path '<msi-novo>' -Previous '<msi-anterior>'
.\scripts\homologar_msi_sandbox.ps1 -Previous '<msi-anterior>' -Current '<msi-novo>' -Licensed '<msi-com-licenca-sintetica>' -WorkDirectory '<pasta-exclusiva-inexistente>'
```

O runner MSI abre um convidado descartável, sem rede nem transferência de área de transferência. O host fornece somente os três pacotes e a pasta de resultados. A execução usa uma conta padrão de laboratório e o administrador do convidado. Os JSONs e logs ficam no local de trabalho escolhido.
