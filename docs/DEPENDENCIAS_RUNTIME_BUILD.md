# Dependências de runtime, build e desenvolvimento

## DBRE 1.3.0

O build usa uma área de staging explicitamente selecionada. As bibliotecas do núcleo e as dependências transitivas são medidas nos arquivos efetivos do pacote. Flet CLI, compilador, WiX e ferramentas de empacotamento são registrados à parte. As ações WiX incorporadas nas tabelas do MSI integram a auditoria do instalador.

| Escopo | Inventário |
| --- | --- |
| Payload Windows x64 de homologação | 33 bibliotecas e 86 arquivos. [CycloneDX do payload](inventarios/dbre-1.3.0-windows-x64.cdx.json) |
| Ambiente de desenvolvimento | 81 distribuições Python. [CycloneDX da venv](inventarios/dbre-1.3.0-desenvolvimento.cdx.json) |
| Ferramentas de compilação | 30 componentes. [CycloneDX de build](inventarios/dbre-1.3.0-build.cdx.json) |
| Catálogo de drivers | 10 grupos disponíveis. [CycloneDX de opcionais](inventarios/dbre-1.3.0-opcionais.cdx.json) |
| Componentes instalados no laboratório | 23 distribuições verificadas em manifestos. [CycloneDX de drivers instalados](inventarios/dbre-1.3.0-drivers-laboratorio.cdx.json) |
| Recursos internos do MSI | 12 streams Binary e dois Icon com tamanhos e SHA-256. [Inventário dos streams](inventarios/dbre-1.3.0-msi-streams.json) |

Os cinco SBOMs foram validados contra o schema CycloneDX 1.6. O gerador preserva as expressões SPDX das distribuições legadas, as declarações ambíguas de metadados e a origem das licenças conferidas do wrapper `sqlcipher3` e de Odfpy. Os drivers e o auxiliar CPython/pip pertencem à conta que fez a obtenção. A venv completa permanece fora da entrada Flet.

## Histórico de dependências do DBRE 1.2.1

## Declarações e presença real

O `pyproject.toml` e `requirements.txt` declaram o mesmo conjunto de runtime. `requirements-drivers.txt` documenta o caminho de instalação e os clientes externos. Não há requisitos adicionais ativos nesse arquivo. O backend de build do pacote é `setuptools.build_meta` com `setuptools>=77`. A distribuição Flet tem uma cadeia de build separada para Flutter, SDK nativo e empacotamento Python.

| Grupo | Observação Windows |
| --- | --- |
| Declarações ativas e diretas | **21**. Interface Flet, drivers, SQLCipher e chaveiro, SSH, bibliotecas de exportação, diagnóstico e atualização de clientes. |
| Dependências transitivas no runtime | **35**. A resolução dos marcadores com as versões instaladas encontrou as **56** distribuições efetivamente presentes. |
| Somente no ambiente Windows | **25** distribuições que a cadeia de build alcança, incluindo ferramentas e dependências transitivas. |
| Inventários originais | 81 no `pip inspect`, na lista JSON e no inventário de licenças. O lock tem 80 entradas. A diferença é `pip 26.3`. A estrutura UTF-8 do inspect estava válida e foi preservada. |
| ABI e versão | Wheels Python puros e extensões Windows x64, incluindo CPython 3.14 e abi3. O Python de build da venv é 3.14.0 e o embarcado é 3.14.10. |

Os pacotes presentes aparecem em `site-packages`, com suas próprias versões e diretórios dist-info. A conferência de RECORD instalados encontrou zero divergências de hash e zero entradas locais ausentes em ambos os conjuntos. Na venv houve 32 entradas externas ao diretório site-packages, sobretudo scripts, tratadas separadamente. Nas 21 comparações com wheels da origem, alguns elementos foram realocados ou omitidos pelo empacotador. Esses casos estão nos dados de conferência, sem divergência de bytes nos membros comparados. Presença em RECORD ou no índice PyPI é evidência de conteúdo e procedência, sujeita à análise dos termos.

## Cadeias relevantes

| Origem | Dependências e função |
| --- | --- |
| `mssql-python 1.19.0` | `azure-identity`, `mssql-python-odbc==18.6.2.2` e `mssql-python-rs==0.5.0` são dependências de runtime. `pyarrow` é extra separado e não consta do payload. [Microsoft](https://learn.microsoft.com/en-us/sql/connect/python/mssql-python/support-lifecycle?view=sql-server-ver16) |
| `ibm_db 3.4.0` e `oracledb 3.4.2` | O primeiro traz IBM CLI dentro do wheel Windows. O segundo inclui os adaptadores Thin e Thick, mas o cliente OCI exigido pelo Thick é externo. |
| `paramiko 4.0.0` | Depende de bcrypt, cryptography, Invoke e PyNaCl em runtime. Os extras GSSAPI podem incluir dependências diferentes em Windows/Linux/macOS. O extra GSSAPI não foi ativado no payload verificado. |
| `requests` e `httpx` | Levam a bibliotecas HTTP, Certifi, IDNA e outros componentes. O bundle Certifi está fisicamente presente e sujeito à MPL-2.0. |
| Flet CLI | Os scripts preparam `flet[cli]` para build. `flet-cli` traz Cookiecutter, Qrcode, Chardet, BinaryOrNot e o pacote de recursos Flet. Cookiecutter leva a Python Slugify e Text Unidecode. Flet Platform Assets usa Pillow e Resvg-Py. Esses pacotes auxiliares estão na venv e não foram incorporados no payload Windows. |
| Ferramentas Python | `pip 26.3`, `setuptools 84.2.1` e `wheel 0.48.0` ficaram na venv. Os avisos vendorizados encontrados são preservados no acervo com escopo de ferramenta. |
| Ferramentas nativas Windows | Flutter **3.47.9**, Dart **3.13.7**, Visual Studio Community **2026** e toolkit MSVC v145. WiX **7.0.1** com UI e Util usa ferramenta para .NET `net8.0`. O ambiente tem `uv 0.9.17`. Os termos de WiX e de Visual Studio foram analisados separadamente. |

O nome de dependência no wheel não identifica todos os componentes compilados para dentro das extensões. O [inventário nativo](INVENTARIO_COMPONENTES_NATIVOS.md) cobre a composição física e suas exceções. O [SBOM](inventarios/dbre-1.2.1-windows-x64.cdx.json) inclui dependências de runtime, ferramentas excluídas da composição instalada, bibliotecas nativas e os dois artefatos MSI. Os grupos e o escopo explícito evitam tratar uma ferramenta usada na compilação como binário redistribuído.

## Linux e macOS

Os resultados abaixo vêm dos marcadores dos manifests e do METADATA local. Avaliam a intenção da resolução, com a família Python 3.14. O resultado final depende dos wheels e das bibliotecas efetivamente usadas no sistema alvo.

| Área | Linux | macOS |
| --- | --- | --- |
| Persistência nativa | O projeto declara `secretstorage>=3.3,<4` apenas em Linux. O Keyring também demanda SecretStorage e Jeepney nesse sistema. O serviço D-Bus/Secret Service e suas bibliotecas externas precisam ser inventariados. | Keyring usa o backend do Keychain. A árvore de dependências analisada não ativa os pacotes SecretStorage, Jeepney e PyWin32-ctypes. |
| Marcadores Windows | `pefile` e `pywin32-ctypes` não são ativos. | `pefile` e `pywin32-ctypes` não são ativos. |
| Wheels e bibliotecas | Os acompanhantes de mssql-python podem ter wheels manylinux e musllinux distintos. Verificar glibc/musl e bibliotecas de sistema, inclusive Kerberos, OpenSSL e gerenciador ODBC, no ambiente final. IBM CLI, Instant Client e fbclient requerem análise de arquivos da plataforma quando incluídos. [Microsoft](https://learn.microsoft.com/en-us/sql/connect/python/mssql-python/installation?view=sql-server-ver17) | Verificar wheels arm64/x86-64 quando aplicáveis, dependências nativas e carregamento dos frameworks no bundle. Termos de SDK Apple e eventual notarização são de build e distribuição e devem ser analisados no payload atual daquela plataforma. |
| Build e entrega | Flutter desktop, compilador e ferramentas GTK/CMake/Ninja conforme o Linux escolhido. | Flutter desktop, Xcode e ferramentas Apple conforme o bundle escolhido. |

As estimativas de fechamento com o inventário local dão **54 pacotes já visíveis e dois ausentes do inventário Windows para Linux** e **54 pacotes visíveis para macOS**. São estimativas de grafo por marcadores, sem prova de instalação, resolução de versões específicas, empacotamento ou licença dos binários dessas plataformas. Para Python 3.11 há marcadores adicionais, como `importlib_metadata` em Keyring, que a resolução verificada em 3.14 não ativa.

## Reproduzir a conferência local

Os dados desta rodada permanecem na pasta de trabalho local ignorada pelo Git. O validador de schema foi carregado de um wheel de referência no processo de auditoria e não foi instalado. As cópias originais do usuário em `%LOCALAPPDATA%\DBRE-LicenseAudit` foram somente lidas.

```powershell
$pyAudit = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
& $pyAudit -B -X utf8 .local/licenciamento/triagem.py
& $pyAudit -B -X utf8 .local/licenciamento/conferir_artefatos.py
& $pyAudit -B -X utf8 .local/licenciamento/preservar_textos.py
& $pyAudit -B -X utf8 .local/licenciamento/classificar.py
& $pyAudit -B -X utf8 .local/licenciamento/gerar_sbom.py
& $pyAudit -B -I -X utf8 scripts/auditar_publicacao.py
```

A extração dos MSIs já foi feita em pastas de evidência com `wix msi decompile`. A etapa `conferir_artefatos` compara esses arquivos extraídos com a versão Windows original. Quando um inventário inspect precisar ser regenerado, use `python -X utf8 -m pip inspect --local` com redirecionamento sem recodificação ou captura de bytes e valide que `version`, `installed` e os campos de metadados existem antes de substituir o arquivo.
