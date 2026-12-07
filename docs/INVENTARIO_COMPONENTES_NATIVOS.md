# Inventário de componentes nativos do DBRE

## DBRE 1.3.0 · Windows x64

O inventário do payload registra caminhos relativos, SHA-256, versão e arquitetura PE quando disponíveis e as bibliotecas importadas. Inclui o executável, Flutter, runtime e extensões nativas do Python, fontes e ativos. Os 12 streams Binary e os dois Icon foram extraídos e têm hashes idênticos nas duas variantes finais do MSI. [SBOM do payload](inventarios/dbre-1.3.0-windows-x64.cdx.json) · [Inventário dos streams MSI](inventarios/dbre-1.3.0-msi-streams.json)

O runtime traz CPython 3.14.10. O motor Flutter e os arquivos de avisos e fontes comparados coincidem com os da 1.2.1, cujo motor corresponde a Flutter 3.47.9 e Dart 3.13.7. Os três CRTs da raiz pertencem à série 14.51.36247.0. O comprovante de elegibilidade e as obrigações do distribuidor precisam ser resolvidos antes da publicação.

A auditoria do payload verifica a ausência de IBM CLI, GSKit, DLLs do Microsoft ODBC acompanhante, drivers Python opcionais e clientes externos. Os avisos e pendências jurídicas estão na [matriz atualizada](MATRIZ_REDISTRIBUICAO.md).

## Histórico DBRE 1.2.1

## Artefatos Windows x64

| Artefato | SHA-256 |
| --- | --- |
| `database_reverse_engineering.exe` | `be82f9ac6aa8a6c421bc4312dfadebd1f5b74516d9fbb6d19717fbec6f0805aa` |
| MSI sem licença | `82d2d9775797b69633799238d83330ca22247648d5ca77c1ef422c0bd64c2d21` |
| MSI com licença sintética de laboratório | `41dd26273875355c0ba6ea2e3b9b3c115bad84f51fed39c4190c85826057fc0c` |

A inspeção usou PE e manifestos dos wheels, extração dos CABs e comparação por SHA-256. Cada CAB reproduziu os 2.917 arquivos da saída Flet e suas notas de versão. A extração separada das tabelas Binary e Icon encontrou 14 recursos por MSI. O executável foi identificado como DBRE 1.2.1.0 na versão PE. A licença sintética altera a variante de teste, não os direitos sobre as bibliotecas empacotadas.

O [inventário por arquivo](inventarios/ARQUIVOS_NATIVOS_WINDOWS.json) contém versões PE, arquitetura, imports, SHA-256, origem e grupo de licenciamento para os 130 PE Flet, todos AMD64, o AOT e as fontes gráficas, além dos recursos extraídos dos MSIs. A presença de uma estrutura de assinatura PE é registrada sem afirmação de validação de confiança. O [inventário por componente](inventarios/COMPONENTES_WINDOWS.json) registra textos e pendências.

## Python, criptografia e clientes

| Componente | Identificação de origem e licença | Presença e situação |
| --- | --- | --- |
| CPython embarcado | 3.14.10. `python314.dll` coincide por SHA-256 com `python-windows-for-dart-3.14.10.zip` do python-build `20261027`. A licença PSF e os avisos próprios dos módulos precisam acompanhar o runtime. [Python](https://www.python.org/downloads/release/python-31410/) · [python-build](https://github.com/flet-dev/python-build/releases/tag/20261027) | DLLs e biblioteca padrão presentes. O ZIP de origem e o payload não continham o texto global do CPython. O texto foi recuperado do tag oficial. |
| SQLite do CPython | `sqlite3.dll` 3.50.4.0. Domínio público pelo SQLite Project. [SQLite](https://www.sqlite.org/copyright.html) | Presente. A licença é distinta da do motor SQLCipher. |
| Tcl e Tk | `tcl90.dll` e `tcl9tk90.dll`. Versão de produto 9.0.4 e versão de arquivo 9.0.2.4. Termos `license.terms` do Tcl e Tk. | Presentes. Textos recuperados das fontes correspondentes. |
| libffi, LibTomMath e módulos nativos padrão | `libffi-8.dll`, `libtommath.dll` e extensões `.pyd` pertencem ao runtime Python. As versões individuais de algumas bibliotecas de origem não constam dos PE. | Presentes. Fechamento dos avisos de cada módulo e de bibliotecas compiladas como parte deles pendente de correlação com o manifesto de build. |
| SQLCipher Community | 4.20.0, verificado em memória pelo próprio módulo do payload. `sqlcipher3 0.6.5` é o wrapper Zlib e traz o motor Community sob licença BSD da Zetetic. [Zetetic](https://www.zetetic.net/sqlcipher/community/) | Presente dentro de `sqlcipher3/_sqlite3.cp314-win_amd64.pyd`. Falta apresentar ao usuário o texto e a atribuição Community na entrega atual. |
| OpenSSL do CPython | 3.5.9. Os arquivos `DLLs/libssl-3.dll` e `DLLs/libcrypto-3.dll` declaram essa versão nos recursos PE. [Licenças OpenSSL](https://www.openssl-library.org/source/license/index.html) | Presentes. Apache-2.0. |
| OpenSSL do SQLCipher | 3.6.0, confirmado por `cipher_provider_version`. [Licenças OpenSSL](https://www.openssl-library.org/source/license/index.html) | Incorporado à extensão SQLCipher. Apache-2.0. |
| OpenSSL do psycopg2-binary | 3.6.3, confirmado nos PE de `libssl` e `libcrypto` com nomes realocados pelo wheel. [Licenças OpenSSL](https://www.openssl-library.org/source/license/index.html) | DLLs em `psycopg2_binary.libs`. Apache-2.0. |
| OpenSSL de cryptography | 4.0.3, identificado pela API OpenSSL do módulo `_rust.pyd` carregado do payload. [Licenças OpenSSL](https://www.openssl-library.org/source/license/index.html) | Incorporado à extensão. Apache-2.0. O wrapper tem alternativa Apache-2.0 ou BSD-3-Clause. |
| libpq | 18.4, identificado no PE e por `libpq_version()` retornando `180004`. [COPYRIGHT do PostgreSQL 18.4](https://github.com/postgres/postgres/blob/REL_18_4/COPYRIGHT) | DLL separada em `psycopg2_binary.libs`. Licença PostgreSQL. |
| libsodium | Incorporado pelo PyNaCl 1.6.2. O wheel inclui o respectivo aviso e a extensão `_sodium.pyd` sem versão própria de biblioteca no PE. | Presente. Preservar licença e fechar a versão exata na revisão da release. |
| Drivers de banco não embarcados | Oracle Instant Client/`oci.dll`, Firebird `fbclient`, e ODBC de sistema usado pelo fallback legado. | Ausentes no payload na forma de cliente/instalador externo. O ODBC acompanhante do mssql-python é outro componente e está presente. |

## Microsoft e IBM

| Conjunto presente | Versão confirmada | Evidência e situação |
| --- | --- | --- |
| `ddbc_bindings` e código mssql-python | 1.19.0 pelo wheel | Código próprio MIT. Wheel inclui CRT separado. |
| `msodbcsql18.dll`, `msodbcdiag18.dll` e `msodbcsqlr18.rll` | DLLs declaram 18.6.2.1. Wheel 18.6.2.2. | [REDIST Microsoft](https://download.microsoft.com/download/1/7/c/17c9447c-dfa6-49e0-abdf-90095a85d986/odbc/eula18/REDIST.TXT) cobre o pacote ODBC integral sob a EULA. Pendência para o formato atual de arquivos avulsos. |
| `mssql-auth.dll` | 1.1.3.0 | Componente de autenticação Microsoft. O termo aplicável ao binário para o formato atual é pendência. [Documentação técnica](https://github.com/microsoft/mssql-python/blob/main/mssql_python/pybind/README.md) |
| `mssql_py_core.pyd` e `mssqlodbc.dll` | wheel `mssql-python-rs` 0.5.0 | MIT para código do projeto declarado pelo upstream. Os avisos de crates e do binário não aparecem no wheel e a ligação a uma revisão de fonte exata precisa ser comprovada. [Projeto upstream](https://github.com/microsoft/mssql-rs) |
| CRT no diretório principal | 14.51.36247.0 | Os três binários coincidem com as cópias x64 do REDIST da instalação Visual Studio 2026. Distribuição condicionada à elegibilidade e aos termos 2026. [REDIST VS 2026](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution) |
| CRTs de wheels e IBM | 14.42.34433.0 para o conjunto mssql, 14.40.33810.0 no pyodbc, 14.29.30139.0 no IBM CLI, e VC12 no IBM CLI | Cópias distintas. A presença em wheels não substitui autorização aplicável a cada binário. O inventário registra hashes, inclusive do arquivo de nome realocado no pyodbc. |
| IBM CLI e GSKit/ICC | CLI 12.1.4, PE 12.1.4000.3294. GSKit 8.0.60.7 e variantes ICC, entre elas 8.9.18.9. | [Conferência da lista IBM](inventarios/IBM_CLI_REDIST_WINDOWS.json). O conjunto atual inclui binários fora da lista. A aprovação do adaptador Apache-2.0 independe da redistribuição do conjunto proprietário. |

## Flutter, Dart, fontes e MSI

- O `flutter_windows.dll` coincidiu com o motor da instalação **Flutter 3.47.9**, revisão do motor `89c39edfdfae2949f6806e4a315c0c08522238b7`. O Dart correspondente é **3.13.7**. O SHA-256 do motor é `30494fb08f9f101a8fbe42568110aaa160efbd7341f3cfe877dc14214be3a233`. O SDK 3.38.2 disponível no ambiente tem bytes diferentes. [Licenças Flutter](https://docs.flutter.dev/resources/faq#which-software-licenses-apply-to-flutter-and-its-dependencies)
- O artefato AOT `data/app.so`, `dart_bridge`, JNI e os plugins Windows de bateria, conectividade, área de transferência, telas, Serious Python, compartilhamento, URLs e janelas foram inventariados. `dart_bridge.dll` coincide com o binário oficial em cache de **1.11.0**. Os demais PE de plugins não declaram as versões de seus pacotes. A matriz vincula versões candidatas e licenças encontradas no cache Pub. JNI e URL Launcher têm múltiplos candidatos. O conjunto de avisos descompactado tem 210 rótulos identificados. Rótulos de avisos podem agrupar dependências do motor e não equivalem a um lock de plugins.
- As fontes Material Icons, CupertinoIcons e KaTeX estão presentes. As 20 fontes KaTeX coincidem por SHA-256 com os arquivos do `flutter_math_fork 0.7.4` no cache Pub e identificam a SIL Open Font License 1.1 no próprio SFNT. A fonte CupertinoIcons do artefato difere em bytes das candidatas completas 1.0.8 e 1.0.9. Material Icons e CupertinoIcons não declaram licença nos campos SFNT inspecionados. O inventário registra hashes e metadados individuais. O acervo preserva `NOTICES.Z` na forma textual integral recuperada. [Avisos Flutter preservados](../licenses/nativos/flutter-3.47.9/flutter-NOTICES-original.txt) · [SIL OFL 1.1](https://openfontlicense.org/open-font-license-official-text/)
- Ambos os MSIs contêm `Wix4UtilCA_X64` com o mesmo hash, imagens WiX UI e recursos próprios. O aplicativo e suas notas são o conteúdo dos arquivos instaláveis. A ação Util é código WiX incorporado e deve ser acompanhada da fonte correspondente e da MS-RL. A ferramenta de build e sua EULA OSMF constam separadamente na matriz. [WiX 7.0.1](https://github.com/wixtoolset/wix/tree/v7.0.1)

Não havia payload Linux ou macOS nesta auditoria. Seus runtimes, binários nativos e licenças de arquivos específicos permanecem pendentes de inspeção.
