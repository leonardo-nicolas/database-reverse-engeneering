# Backup portátil do Assistente de Engenharia Reversa

Abra **Configurações → Backup**. Em **Gerar backup**, confira as preferências elegíveis, sugestões públicas de driver e todos os prompts salvos. Expanda cada prompt, revise título e Markdown e clique em **Autorizar backup deste prompt** ou use **Autorizar todos os prompts válidos**. Se houver alerta ou autorização em lote, digite os seis dígitos exibidos no diálogo local. A seleção é vinculada ao texto exato, independentemente da expansão ou recolhimento dos controles. Uma alteração efetiva revoga a autorização; eventos sem mudança de texto não a revogam. Nenhuma heurística de conteúdo veta definitivamente um prompt estruturalmente válido. O botão permite revogar autorizações. Nenhuma edição modifica o cofre. Salve as alterações da guia Prompt IA antes de gerar o backup. As sete preferências da guia Geral são elegíveis quando salvas e válidas. A revisão identifica separadamente as preferências que ainda não estão gravadas no cofre e as que possuem valores incompatíveis; não inventa valores padrão nem modifica o cofre ao exportar. Se houver preferências ausentes, confira a guia Geral, clique em Salvar e reabra Backup. Use Selecionar todas as preferências para incluir também host/IP e diretório, que começam desmarcados por privacidade. Antes de gravar, confira a quantidade selecionada por categoria. Se houver omissões, confirme expressamente o backup parcial ou volte à revisão. A aplicação mostra progresso indeterminado durante a validação e gravação, valida a representação serializada, verifica os bytes temporários antes da publicação atômica e apresenta um diálogo de sucesso com as contagens reais ou de erro com o código de diagnóstico. Escolha a pasta e um nome novo para o arquivo.

No destino, abra o aplicativo com o cofre local e use **Analisar arquivo**. A análise mostra a versão, as entradas sanitizadas e sua situação. Selecione os itens desejados, revise os conflitos e confirme **Restaurar backup**. Novos valores de preferências e sugestões de driver vêm marcados, exceto host/IP e diretório, que exigem seleção explícita. Prompts e substituições exigem seleção individual. A seleção permanece independente do estado de expansão dos controles; o diálogo final informa quantos itens serão restaurados por categoria. As alterações confirmadas são persistidas ao concluir a restauração.

## Formato versão 1

O arquivo `.dbrebackup` usa JSON em UTF-8 sem BOM e sem compactação. Quatro chaves compõem o objeto raiz.

| Chave | Contrato |
| --- | --- |
| `format` | String fixa `assistente-engenharia-reversa/backup-portatil`. |
| `version` | Inteiro `1`. |
| `data` | Objeto com `preferences`, `odbc_drivers` e `prompts`. Use objeto ou listas vazias para omitir uma categoria. |
| `sha256` | 64 caracteres hexadecimais minúsculos do SHA-256 do objeto raiz sem `sha256`. |

O cálculo usa o equivalente a `json.dumps(objeto, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')`. O checksum detecta alterações acidentais. A validação do esquema e a revisão continuam necessárias porque qualquer autor pode recalculá-lo.

### Exemplo sintético de conteúdo `data`

```json
{
  "preferences": {"theme": "light", "grid_page_size": 100, "engine": "sqlite"},
  "odbc_drivers": ["ODBC Driver 18 for SQL Server"],
  "prompts": [{"title": "Análise pública ☕", "body": "# Exemplo\n\nAnalise somente dados fictícios.  \n"}]
}
```

O arquivo comporta até 4 MiB e 200 prompts, com até 200 caracteres no título e 1.000.000 no corpo. Para exportações maiores, distribua a seleção entre arquivos. Chaves duplicadas, campos extras, números fora dos tipos previstos, estruturas profundas e texto estruturalmente inválido invalidam o arquivo inteiro. A implementação usa a biblioteca padrão do Python. Destinos em Windows usam publicação com renomeação que recusa um nome preexistente. Em Linux e macOS, a publicação sem sobrescrita usa um link atômico no diretório escolhido e requer suporte a hard links naquele sistema de arquivos.

## Classificação das persistências

| Persistência atual | Política | Restauração |
| --- | --- | --- |
| `preferences.theme` | Permitido. `dark` ou `light`. | Adiciona se ausente. Divergências preservam o destino por padrão. |
| `preferences.grid_page_size` | Permitido. Inteiros 10, 25, 30, 50, 100, 200 ou 500. | Mescla por chave de preferência, com seleção explícita em conflito. |
| `preferences.engine` | Permitido. Valores fixos `sqlite`, `sqlserver`, `oracle`, `firebird25`, `firebird3`, `mysql`, `mariadb`, `postgresql` e `db2`. | Altera apenas o SGBD inicial quando selecionado. |
| `preferences.host` e `preferences.output` | Permitidos por seleção explícita. Endereço e caminho locais podem identificar recursos privados; começam desmarcados. | Adiciona ou substitui quando selecionado, sem iniciar conexão. |
| `preferences.cache` e `preferences.restore_last_connection` | Permitidos como booleanos. Não inclui metadados, histórico ou credenciais. | Restaura somente a preferência; não conecta automaticamente. |
| Demais chaves de `preferences` | Excluídas até classificação explícita no esquema. | As chaves já existentes no destino são mantidas. |
| `stages[].title` e `stages[].body` | Condicionais. Cópia revisada como pública, dentro dos limites e autorizada pelo usuário quando sinalizada. | Mescla por título e conteúdo normalizados para comparação. |
| Etapa fixa de engenharia reversa e campos adicionais em `stages` | Excluídos. A primeira é gerada pela aplicação. Campos livres ou futuros podem conter dados privados. | A etapa fixa permanece na primeira posição. Campos extras de uma etapa local permanecem ao substituir título e corpo. |
| `library_paths.sqlserver_odbc` | Condicional. Apenas os nomes públicos `ODBC Driver 17 for SQL Server` e `ODBC Driver 18 for SQL Server`. | Anexa as sugestões elegíveis ausentes, respeitando o limite local de 100. A seleção de drivers e a verificação de versão do servidor seguem o fluxo de conexão. |
| `library_paths.firebird`, `oracle`, `ssh_key` e categorias futuras | Excluídos. Caminhos, nomes livres, DSNs, arquivos e chaves são específicos do destino. | Mantidos localmente. |
| `history`, `ssh_history` e `proxy_history` | Excluídos integralmente. Inclui IDs, rótulos, usuários, destinos, portas, opções, chaves, certificados, flags de autenticação, TLS, host keys e rotas. | Sem inserção de perfis ou rascunhos. O backup não chama a API de histórico para gerar a projeção. |
| `last_connection_id`, `route_histories_bootstrapped`, tabela `info` | Excluídos. São referências ou marcações internas do cofre. | Intactos. |
| `metadata:*` e exportações de inventários, rotinas e prompts gerados | Excluídos. Podem conter catálogos, SQL, comentários, nomes e conteúdo de clientes. | Intactos. |
| `native_clients`, DLLs, versões instaladas, arquitetura detectada e resultado de atualizações | Excluídos. Instalação e detecção pertencem ao computador atual. | O aplicativo identifica os clientes disponíveis no destino. |
| SQLCipher, arquivos auxiliares, backups de recuperação, credenciais nativas e material criptográfico | Excluídos. Inclui `config.db`, `.keycheck`, WAL/SHM, journals, cópias legadas, material do Credential Manager, HKDF e Fernet. | O destino mantém seu cofre, seu verificador e sua própria chave-mestra. |
| Arquivos SSH, `known_hosts`, logs de inicialização, logs de backup e logs pós-instalação | Excluídos. São material de autenticação ou rastros locais. | Permanecem separados do arquivo portátil. |
| Estado em memória da sessão, resultados de descoberta, exportações e seleção atual de usuário | Excluídos. Não são preferências portáteis gravadas no cofre. | A conexão em uso permanece independente. |

### Texto público

A revisão é local. As heurísticas são apenas alertas, inclusive para padrões que aparentam representar credenciais, chaves, endereços e referências externas. Um alerta exige confirmação digitada, individual ou em lote, vinculada ao título e corpo exatos de cada prompt. O código de seis dígitos é gerado localmente para evitar confirmação acidental; não autentica, não criptografa e não sai do processo. Alterações efetivas revogam a confirmação. Na importação, os prompts são apresentados como texto literal para nova revisão e seleção explícita, sem executar SQL, HTML ou abrir links. Os limites estruturais, esquema fechado, checksum e exclusão de históricos, conexões e credenciais do cofre continuam obrigatórios. **Atenção:** informações sensíveis digitadas manualmente dentro de um prompt podem ser exportadas se o usuário confirmar. O arquivo permanece legível em texto, sem criptografia; não compartilhe segredos nem dados de clientes. O formato v1 é mantido, mas versões antigas podem recusar textos sinalizados ou acima de seus limites anteriores.

É necessária uma classificação humana porque texto aparentemente comum pode identificar clientes ou conter um segredo arbitrário. Exclua ou reescreva trechos cuja divulgação não esteja autorizada. As prévias do backup mostram Markdown literal. Unicode, emojis, quebras de linha, indentação e espaços significativos são gravados conforme selecionados.

### Identidade e transação

Preferências usam a chave do esquema e comparação com o tipo exato. Sugestões ODBC são identificadas pelo nome público, desconsiderando caixa e espaço externo para comparar itens já armazenados. Títulos dos prompts usam NFC, remoção de espaço externo, equivalência entre CRLF e LF e comparação sem distinção de caixa. Corpos usam NFC e equivalência de quebras de linha somente para a comparação. O corpo persistido mantém o texto selecionado. Um título equivalente com corpo distinto cria conflito.

Uma etapa nova entra no fim da lista. Uma substituição explícita de uma única etapa compatível conserva sua posição. Se houver múltiplas etapas locais com o mesmo título, ou se a etapa local tiver estrutura de texto inválida, o conteúdo local é preservado. Registros legados repetidos não são apagados. A primeira etapa continua gerada pelo aplicativo. Identidades de banco, SSH e proxy, inclusive a equivalência de portas padrão e a distinção de caixa para logins, continuam sob as regras do gerenciador local, fora da restauração.

A análise guarda em memória o conteúdo que foi validado. A aplicação verifica novamente os valores, recalcula o plano com o cofre bloqueado para outras escritas e aplica a seleção em um único `BEGIN IMMEDIATE`. Se as configurações consideradas mudarem após a análise, a restauração pede uma nova prévia. Depois de uma aplicação, analisar novamente o mesmo arquivo permite ver o que já é duplicado. O cancelamento é observado antes da publicação ou do commit.

## Auditoria e recuperação

O log usa UTF-8 e rotação de 256 KiB com até duas cópias. Em Windows, fica em `%LOCALAPPDATA%\AssistenteEngenhariaReversa\PosInstalacao\backup_portatil.log`. Em outros sistemas, fica em `PosInstalacao` no diretório local do cofre. Registra operação, duração, resultado e contagens. Se o diretório estiver indisponível, a aplicação tenta emitir um aviso reduzido na saída de diagnóstico. Dados do arquivo, destinos, mensagens brutas e dados de autenticação ficam fora do log.

O backup portátil é legível em texto e pode ser restaurado com a chave local de outro cofre. Para recuperar as credenciais de um cofre original, é necessário usar os procedimentos próprios de recuperação desse cofre e seu material nativo legítimo.

### Teste dirigido do arquivo exportado

Execute `python -B -m unittest discover -s tests -p test_backup_export_file.py -v`. A suíte grava backups sintéticos em diretórios temporários, compara sete preferências, duas sugestões ODBC e 18 prompts com o JSON em disco, valida o SHA-256 e verifica falhas, cancelamento e proteção contra sobrescrita. Não utiliza o cofre real ou servidores. A suíte `test_portable_backup.py` complementa a validação com interface, seleção e restauração em cofres descartáveis. Backups antigos v1 continuam legíveis; leitores antigos poderão rejeitar as novas chaves de preferências.
