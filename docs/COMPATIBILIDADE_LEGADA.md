# Compatibilidade legada

## Cofre e dados por usuário

| Identificador | Tratamento em DBRE |
| --- | --- |
| Diretório `AssistenteEngenhariaReversa` | Mantido sob `%LOCALAPPDATA%` no Windows e sob a resolução anterior do `platformdirs` no Linux e macOS. |
| Serviço do gerenciador de credenciais | Mantido. A conta continua vinculada ao caminho absoluto canônico de `config.db`. |
| Contexto HKDF, domínios e HMAC do verificador | Mantidos. A troca de namespace Python não faz rekey nem altera `.keycheck`, SQLCipher, Fernet ou a identidade das credenciais. |
| Histórico, preferências, estágios e inventários | Mantidos no cofre existente. Arquivos de clientes nativos e logs continuam nas pastas usuais. |
| Backup portátil v1 | O identificador de produto, o esquema e o checksum permanecem iguais. Novos arquivos usam `.dbrebackup` e a seleção também aceita `.sdrebackup`. |

A abertura automática continua conservadora. A decisão de recuperar um cofre corrompido exige confirmação e comprovação da chave original. Mover o arquivo físico isoladamente entre perfis não transporta a chave nativa nem atualiza o verificador. Para transportar dados públicos, use a guia **Backup**.

Um teste com fontes anteriores criou um cofre SQLCipher sob credencial descartável real do Windows. O código DBRE o abriu no mesmo caminho e recuperou os três tipos de credencial. A chave-mestra, `config.db`, `.keycheck` e os payloads dos históricos foram comparados. Um backup gerado pela versão anterior foi restaurado em outro cofre descartável, com aplicação de um item e duas repetições sem escrita lógica adicional.

## Pacote e variáveis de ambiente

Imports novos usam `dbre` e o entry point instalado chama `dbre.startup:run_desktop`. Atualize um chamador Python que importava o namespace interno anterior.

| Interface | Nome atual | Compatibilidade |
| --- | --- | --- |
| Interpretador de build | `DBRE_PYTHON` | Lê `SDRE_PYTHON` quando o nome atual está ausente. |
| Saída sem emojis | `DBRE_NO_EMOJI` | Lê `SDRE_NO_EMOJI` quando o nome atual está ausente. |
| Execução sem pausa | `DBRE_NO_PAUSE` | Lê `SDRE_NO_PAUSE` quando o nome atual está ausente. |
| Teste de backup com gerenciador de credenciais | `DBRE_BACKUP_TESTAR_COFRE_NATIVO` | O teste ainda aceita `SDRE_BACKUP_TESTAR_COFRE_NATIVO` com a mesma precedência. |

Esses aliases são de transição. A auditoria os permite em pontos delimitados. A configuração de runtime usa a identidade DBRE.

## Compatibilidade MSI

A versão de aplicação e do MSI neutralizado passou de 1.2.0 para 1.2.1. O `UpgradeCode`, os GUIDs e as chaves efetivas dos atalhos individuais, a identidade do componente de notas e as pastas de instalação foram preservados. O `ProductCode` continua calculado por versão e arquitetura. O novo arquivo principal recebe outro componente porque seu caminho de chave mudou. A atualização maior remove o pacote anterior antes da cópia dos novos arquivos, dentro do mesmo escopo.

Os atalhos globais têm componentes próprios porque os marcadores de registro mudaram. Os GUIDs anteriores continuam associados às chaves dos atalhos individuais. Os marcadores dos atalhos globais usam `HKCU`, conforme a validação de atalhos diretos do Windows Installer. Os arquivos `.lnk` globais continuam nas pastas compartilhadas, sob a condição `ALLUSERS = 1`. As chaves são marcadores do MSI e não pertencem à persistência do aplicativo. [ICE43](https://learn.microsoft.com/en-us/windows/win32/msi/ice43) [ICE57](https://learn.microsoft.com/en-us/windows/win32/msi/ice57)

A comparação das tabelas confirmou 1.224 componentes de payload com identidade estável, além dos três atalhos individuais e do componente de notas. O mesmo `ProductCode` nas duas variantes da versão 1.2.1 identifica opções mutuamente exclusivas de licenciamento da mesma versão.

Automação nova usa as propriedades `DBRE_DESKTOP` e `DBRE_ACCEPT_LICENSE`. Os identificadores privados de diálogos e ações do MSI usam `DBRE`. A desinstalação opera sobre o pacote, seus arquivos instalados e atalhos. Os dados de cada perfil ficam fora dessas pastas.
