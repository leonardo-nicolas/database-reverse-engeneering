# Homologação MSI no Windows

O pacote 1.3.0 é compilado em WiX 7.0.1 com UI e Util 7.0.1. O empacotador verifica versão e arquitetura do executável, aplica a validação ICE e compara os arquivos extraídos do CAB com o payload auditado e as notas de versão. A licença sintética faz parte apenas de uma variante privada de teste.

| Verificação | Evidência |
| --- | --- |
| Identidade | ProductCode distinto da 1.2.1. UpgradeCode preservado, 1.807 componentes com o mesmo caminho e identidade e três atalhos globais preservados. |
| Arquitetura e metadados | Executável PE AMD64 com nome de produto Assistente de Engenharia Reversa, versão 1.3.0 e recursos do Flutter. |
| Inspeção | ICE aprovado e 1.816 arquivos do CAB conferidos byte a byte, incluindo as notas de versão. |
| Escopo individual | O candidato anterior com o mesmo payload passou a sequência completa na conta padrão, com boot, atualização 1.2.1 → 1.3.0, preservação de hashes e atalhos, remoção e aceite silencioso da licença sintética. No MSI regenerado, instalação, abertura do DBRE, confirmação e remoção interativas concluíram. Na conta padrão, os logs registraram retorno 0 na instalação, na remoção e na instalação da base 1.2.1. |
| Escopo global | Instalação e boot, desinstalação, atualização da 1.2.1, ausência de produto duplicado, atalhos e hashes do cofre passaram no MSI regenerado. Duas contas padrão preservaram seus dados e drivers durante o upgrade global. |
| Validação visual | Instalação individual no assistente, criação do atalho, abertura opcional do DBRE, leitura das notas incorporadas, confirmação própria da desinstalação e desaparecimento do atalho. A barra mudou de preenchimento e o texto de status mudou durante a remoção. |
| Licença sintética no assistente | O texto apareceu antes do aceite. Avançar seguiu o estado da caixa de seleção. Retirar a seleção desabilitou Avançar, e cancelar retornou 1602. Para essa prova, o pacote permaneceu sem instalar. |

O compilador WiX reportou WIX1101 para fontes sem idioma de recurso. A validação ICE permaneceu habilitada. Os hashes do executável, do wheel e de cada MSI ensaiado constam no [JSON consolidado](inventarios/homologacao-dbre-1.3.0.json).

O candidato inicial delegava a leitura do TXT ao shell. Na sessão limpa, o shell solicitou um aplicativo de leitura. O MSI regenerado renderizou as notas dentro do próprio assistente e manteve o TXT instalado. Os dois formatos foram gerados a partir do mesmo texto validado. A comparação com a 1.2.1 e a inspeção das tabelas Binary e Icon foram repetidas nos dois arquivos regenerados. [Inventário dos streams MSI](inventarios/dbre-1.3.0-msi-streams.json)

O lançador no host prepara a entrada somente leitura e a pasta de evidências do Sandbox. O convidado executa o Windows Installer a partir de cópias locais dos MSIs. A revisão automática bloqueou a primeira solicitação por ambiguidade sobre o ambiente de execução do instalador. A separação do lançador e do convidado permitiu executar os ensaios dentro do Sandbox.

Na repetição do instalador de homologação, um timeout do roteiro individual causou 1618 no escopo global, pois a primeira operação Windows Installer seguia ativa. Uma rodada serializada concluiu os dois escopos no candidato anterior e confirmou a ausência de Python e pip de sistema no PATH. A última sessão foi encerrada por solicitação do responsável durante a sequência individual. Ficaram sem resultado nessa rodada o upgrade individual completo, a repetição do aceite silencioso e as duas instalações individuais simultâneas em contas diferentes. [Relatório de isolamento](RELATORIO_ISOLAMENTO_USUARIOS.md) · [Registro consolidado](inventarios/homologacao-dbre-1.3.0.json)
