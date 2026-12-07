# Builds do Assistente de Engenharia Reversa

Na 1.3.0, o staging inclui o núcleo, o manual Markdown, as consultas SQL e os avisos verificados. Use `--mode source` na árvore de trabalho, `--mode stage` na entrada preparada e `--mode payload` na saída efetiva do Flet. O modo `-ParaDistribuicao` do MSI consulta separadamente a decisão de redistribuição para o SHA-256 do artefato.

Os artefatos 1.3.0 deste trabalho são para laboratório. Consulte o [relatório MSI](docs/RELATORIO_HOMOLOGACAO_MSI.md), o [inventário](docs/INVENTARIO_COMPONENTES_NATIVOS.md) e a [decisão de redistribuição](docs/inventarios/redistribuicao-1.3.0.json).

O **Database Reverse Engineering Assistant (DBRE)** usa Flet, CPython 3.14 estável de 64 bits e uma cadeia nativa de Flutter por sistema. Os scripts preparam uma entrada descartável, preservam a `.venv` de desenvolvimento e auditam o payload antes de anunciar sucesso.

## Windows x64

Instale Python 3.14 x64, Flutter com desktop Windows e Visual Studio com **Desktop development with C++**, MSVC e Windows SDK. O volume temporário precisa permitir a criação de links simbólicos de diretório pelo processo de build. Os scripts só testam essa capacidade.

```powershell
.\gerar-executavel.ps1 -NoEmoji
.\gerar-executavel.bat -NoEmoji
```

Em uma `.venv` já preparada com os requisitos do projeto e `flet[cli]`, use `-ReuseVenv`. A saída é uma pasta nova em `dist/windows-x64` com `database_reverse_engineering.exe`, a aplicação e o runtime. Use a pasta completa para homologação ou gere o MSI de laboratório. Não publique antes de uma nova auditoria de licenciamento.

## Linux e macOS

Use Flutter desktop, CPython 3.14 x64 ou arm64 e os requisitos da plataforma. No Linux, o build usa a cadeia C/C++, CMake, Ninja e GTK 3. No macOS, use Xcode completo e as ferramentas de linha de comando correspondentes.

```sh
sh ./gerar-executavel.sh --no-emoji
```

Use `--reuse-venv` com um ambiente já preparado. O PowerShell 7 também pode chamar `gerar-executavel.ps1` nessas plataformas. A saída usa `dist/<plataforma>-<arquitetura>` com o binário Linux ou bundle macOS. A validação de assinatura e notarização é uma etapa de lançamento separada.

## Proteção da distribuição

Use os scripts da raiz. O manifesto em `scripts/auditar_publicacao.py` copia somente o entry point, os módulos de runtime, os ícones originais, a ajuda Markdown, os textos legais selecionados e os exemplos SQL distribuíveis. O manifesto não inclui requirements-drivers.txt nem os componentes instalados no perfil do usuário. O arquivo TOML da raiz aponta para uma entrada preparada e os scripts usam uma cópia com o caminho ajustado no temporário. A auditoria pós-build percorre a distribuição mesmo quando seus arquivos seriam ignorados pelo Git.

O empacotador preserva as fontes Python do aplicativo e das bibliotecas para evitar gravar os caminhos da máquina em metadados de bytecode. A auditoria bloqueia a presença de drivers opcionais (inclusive IBM CLI, Microsoft ODBC avulso e bibliotecas associadas) no novo payload, mesmo se originários de um build reutilizado. O gerenciador de drivers obtém esses componentes diretamente na máquina de cada usuário. O acervo público licenses/MANIFESTO.json, quando disponível, é validado por hash e usado para gerar o catálogo legal offline. A falta do acervo não é uma aprovação de licença. Os avisos legais e o bundle de certificados públicos de terceiros continuam no payload. Os logs de build ficam em `PosInstalacao` no perfil do usuário, com destino alternativo por `-LogDirectory` no PowerShell ou `DBRE_BUILD_LOG_DIR` no shell.

```powershell
$pythonBuild = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
& $pythonBuild -B -I scripts/auditar_publicacao.py
& $pythonBuild -B -I scripts/auditar_publicacao.py --mode payload --root '<pasta-do-build>'
```

As opções de ambiente `DBRE_PYTHON`, `DBRE_NO_EMOJI` e `DBRE_NO_PAUSE` permitem selecionar o interpretador e ajustar a execução em terminais e automação.

## Instalador MSI Windows

Use WiX Toolset **7.0.1** e as extensões **UI e Util 7.0.1**. As fontes ficam em `installer/` e `installer-assets/`. O script aplica a auditoria do payload e a validação ICE independente, extrai o CAB incorporado para confirmar seus arquivos e gera SHA-256 na pasta `installer-output/msi`.

Cada pasta de saída contém o MSI tecnicamente validado e o arquivo SHA-256. A aprovação técnica não significa autorização de redistribuição. As fontes geradas, as notas intermediárias e os símbolos WiX ficam junto aos logs locais de compilação.

```powershell
.\gerar-instalador-msi.ps1 -BuildDir '<pasta-do-build>' -Version '1.3.0' -NoPause
.\gerar-instalador-msi.ps1 -BuildDir '<pasta-do-build>' -Version '1.3.0' -LicenseFile '<texto-autorizado.txt>' -NoPause
& $pythonBuild -B validar_fontes_msi.py
wix msi validate '<arquivo.msi>'
```

A licença TXT é opcional e passa por conversão para RTF. As duas variantes são opções para a mesma versão. Selecione somente uma para distribuição. Em automação, a variante licenciada exige `DBRE_ACCEPT_LICENSE=1` após a aceitação dos termos. Use `DBRE_DESKTOP=1` para o atalho opcional.

O escopo individual usa a pasta de programas do usuário. O escopo global usa Program Files e diretórios comuns do Windows. A instalação e a desinstalação tratam o aplicativo e seus atalhos. A persistência individual continua sob responsabilidade de cada perfil.

Consulte a [compatibilidade legada](docs/COMPATIBILIDADE_LEGADA.md), a [auditoria de publicação](docs/AUDITORIA_PUBLICACAO.md) e a [matriz de homologação](docs/HOMOLOGACAO_NEUTRALIZACAO.md).


### Caminhos longos no Windows

O build Windows atualiza o recurso de manifesto do executável não assinado antes da auditoria do payload. A alteração preserva as configurações existentes e declara longPathAware=true. O gerador MSI verifica essa declaração e rejeita builds antigos que não a possuam. O gerenciador usa caminhos absolutos estendidos nas operações de arquivos e mantém os caminhos normais de importação e execução do pip. Nenhuma chave do Registro é alterada. A política LongPathsEnabled do Windows continua relevante para programas externos que não usam caminhos estendidos explicitamente.

Teste dirigido, sem rede ou bancos:

    python -B -m unittest discover -s tests -p test_windows_long_paths.py -v

Verifique a declaração no build concluído:

    python -B -I scripts/enable_windows_long_paths.py <executavel> --check


### Licença do DBRE e publicação

O staging inclui LICENSE, NOTICE e THIRD_PARTY_NOTICES.md e gera cópias locais para a guia Sobre. O wheel declara Apache-2.0 para o código original e inclui os três documentos nos metadados. A adoção da licença não libera o MSI: a matriz de redistribuição e a barreira por SHA-256 permanecem obrigatórias. Refaça a auditoria para o artefato exato antes de publicar.
