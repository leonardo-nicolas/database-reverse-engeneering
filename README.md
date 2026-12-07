# Assistente de Engenharia Reversa

O DBRE 1.3.0 está em [homologação](docs/RELATORIO_HOMOLOGACAO_DBRE_1_3_0.md). O núcleo inclui Flet, SQLite, SQLCipher, o cofre e as exportações. Para outros SGBDs ou SSH/proxy, use **Configurações → Drivers Python**. A [documentação de drivers](docs/DRIVERS_SOB_DEMANDA.md) descreve instalação, reparo, remoção e requisitos de cada plataforma.

**Database Reverse Engineering Assistant (DBRE)** é um aplicativo desktop independente para inventariar e documentar bancos de dados. Catalogar tabelas, colunas, views, índices, relacionamentos e rotinas ajuda a entender regras de negócio e a preparar metadados para análise humana ou por IA. A interface usa Flet e consulta as origens em leitura.

O pacote Python é `dbre`. Repositório: https://github.com/leonardo-nicolas/database-reverse-engeneering.

## Licença

O código original do DBRE é disponibilizado sob a [Apache License 2.0](LICENSE), no alcance dos direitos do titular. Copyright 2026 Leonardo Nicolas. Consulte [NOTICE](NOTICE), [autoria](AUTHORS.md) e [avisos de terceiros](THIRD_PARTY_NOTICES.md). As bibliotecas e os drivers mantêm seus termos próprios. A adoção da licença não autoriza automaticamente a redistribuição do instalador Windows; a aprovação continua vinculada ao artefato e SHA-256.

## Instalação: núcleo e drivers sob demanda

Use CPython 3.11 ou superior com wheels compatíveis dos drivers. Para o build distribuível, use CPython 3.14 estável de 64 bits. O núcleo está em `requirements.txt`. Os drivers Python são opcionais e podem ser obtidos na guia Configurações → Drivers Python. Para desenvolvimento e homologação, `requirements-drivers.txt` permite instalar o conjunto completo na venv, após revisar os termos dos fornecedores. Esse arquivo não integra o build distribuível.

```powershell
# Windows / PowerShell 7
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe app.py
```

```bash
# Linux / macOS
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python app.py
```

Também há `iniciar.ps1` e `iniciar.sh`. Firebird pode exigir `fbclient`, Oracle 11g requer Instant Client em modo Thick, e o fallback ODBC do SQL Server 2008 R2 exige um driver ODBC nativo. `sqlcipher3` requer wheel compatível com o Python e o sistema. Os scripts de build preparam a entrada auditada do Flet e usam o ícone de banco de dados de `assets/icon.svg`. [Compilação e instalador](BUILD-README.md)

## Gerenciamento de componentes e ajuda

Cada perfil de usuário baixa diretamente do PyPI os wheels oficiais dos drivers opcionais. O DBRE prepara e verifica os pacotes, apresenta os avisos legais e instala somente após confirmação. No Windows, a pasta é LocalAppData/AssistenteEngenhariaReversa/drivers_python, segregada por ABI. O primeiro carregamento usa a mesma sessão do aplicativo; versões ou bibliotecas nativas já carregadas não são substituídas em memória. O auxiliar Python/pip também é obtido por usuário quando necessário (Windows CPython 3.14).

A janela **Ajuda**, depois da engrenagem, contém as guias Ajuda (Markdown), Licenças de terceiros (grid com filtro, paginação e modais de textos) e Sobre. Os componentes nativos externos continuam sujeitos aos procedimentos oficiais. A auditoria de licenciamento da versão anterior não libera o novo MSI: refaça a verificação dos binários e avisos restantes antes da distribuição.

## Inicialização do aplicativo

A janela exibe a tela de carregamento antes de importar a interface e abrir o cofre. Ela mostra a versão e a etapa atual, enquanto as leituras de preferências, históricos, bibliotecas e prompts rodam em uma thread de trabalho. Consultas online de atualizações continuam disponíveis por ação explícita em **Configurações → Atualizações**.

Falhas durante a inicialização têm uma mensagem na própria janela, com a etapa e a referência técnica da exceção. Se o cofre estiver indisponível, o aplicativo oferece a sessão sem persistência como de costume.

O arquivo `PosInstalacao/inicializacao.log` fica no diretório de configuração do usuário. No Windows, o caminho é `%LOCALAPPDATA%\AssistenteEngenhariaReversa\PosInstalacao\inicializacao.log`. O log inclui a versão, o tempo de cada etapa desde o início e o tempo total até a abertura da interface ou a tela de erro. Os diagnósticos incluem apenas a classe da exceção e as referências de código.

Os testes de inicialização usam o ambiente virtual do projeto.

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_startup.py -v
```

## Backup portátil

Em **Configurações → Backup**, gere um arquivo `.dbrebackup` com tema, SGBD inicial, paginação, sugestões públicas de drivers ODBC e cópias de prompts Markdown que você revisar como públicas. No destino, analise o arquivo, revise novos itens, duplicados e conflitos e confirme a restauração. A aplicação usa o cofre local e preserva os valores em conflito por padrão.

Conexões, credenciais e arquivos de clientes nativos são configurados em cada máquina. O backup portátil é um arquivo JSON legível para compartilhar apenas conteúdo público. A recuperação do cofre original segue o procedimento descrito na próxima seção.

O [formato e a classificação das persistências](BACKUP_PORTATIL.md) detalham os limites, a mesclagem e o log `PosInstalacao/backup_portatil.log`. O [relatório de homologação](RELATORIO_HOMOLOGACAO_BACKUP_PORTATIL.md) reúne evidências e comandos PowerShell.

## Compilação e distribuição

Os scripts geram builds nativos para Windows, Linux ou macOS a partir de uma entrada auditada. No Windows, o executável é `database_reverse_engineering.exe`. O instalador opcional usa WiX 7.0.1, permite escopo individual ou global e preserva os dados de cada perfil. [Instruções de build e MSI](BUILD-README.md)

A preparação da publicação é local. O relatório de auditoria documenta a seleção das fontes, a inspeção do payload, os componentes externos e a estratégia para criar um histórico público independente. A licença Apache-2.0 foi formalizada por autorização do mantenedor; a revisão de direitos de terceiros e a autorização de cada artefato continuam independentes. [Auditoria de publicação](docs/AUDITORIA_PUBLICACAO.md)

## Cofre SQLCipher e sistema operacional

O **arquivo `config.db` é SEMPRE SQLCipher**, nunca SQLite comum. O cofre nativo do usuário guarda **somente uma chave mestra aleatória de 256 bits**: Windows Credential Manager, macOS Keychain ou Linux Secret Service/D-Bus. **HKDF-SHA256 mantém as quatro chaves de dados existentes**, sem rekey adicional: `sqlcipher` (criptografia das páginas do arquivo), `database` (senhas e chaves do banco de origem), `ssh` (senhas e passphrases dos saltos) e `proxy` (senhas do proxy). Os três grupos de credenciais são criptografados com **Fernet autenticado e reversível**, cada qual com sua chave derivada. Uma quinta derivação exclusiva, `verifier`, produz um HMAC de identificação da chave-mestra para o arquivo auxiliar `config.db.keycheck` (sem senha nem chave no arquivo). As senhas não são hasheadas porque precisam ser recuperadas para autenticar. A chave mestra não é registrada em arquivos, relatórios ou logs.

**Migração automática de configurações anteriores:** o projeto antigo usava a mesma chave mestra tanto no SQLCipher quanto no Fernet. Quando reconhece a base antiga, a versão atual cria uma **cópia de segurança ainda criptografada** (`config.db.pre-hkdf-*`), muda a chave SQLCipher com `PRAGMA rekey`, reconverte os tokens Fernet legados e verifica o resultado. Se a migração falhar, tenta restaurar os bytes originais e impede o uso do cofre até que o problema seja corrigido. Uma queda entre o rekey e a atualização dos tokens pode ser recuperada na próxima abertura graças à versão persistida. Mantenha a cópia pré-HKDF até validar as conexões salvas. Ela continua protegida pela chave legada. O formato de backup não é um arquivo plaintext.

Pasta padrão de configuração por usuário:

| Sistema | Local (resolvido por `platformdirs`) |
|---|---|
| Windows | `%LOCALAPPDATA%\AssistenteEngenhariaReversa\config.db` |
| Linux | `$XDG_CONFIG_HOME/AssistenteEngenhariaReversa/config.db` ou `~/.config/...` |
| macOS | `~/Library/Application Support/AssistenteEngenhariaReversa/config.db` |

O usuário pode configurar: tema claro/escuro, SGBD e host/IP inicial, diretório de exportação, opção de restaurar a última conexão, armazenamento de inventários, e etapas de prompts customizados. As opções de host/usuário/porta/charset/caminho, flags TLS/charset/driver, proxy, saltos SSH e credenciais entram no **histórico** depois de uma conexão final confirmada e se a opção de lembrar estiver marcada. O teste **bem-sucedido** de um salto SSH ou de um proxy também pode salvar **somente a credencial daquele componente**, mesmo que o login final no banco ainda não tenha ocorrido, desde que a opção de lembrar esteja ativa. Selecionar uma conexão do histórico preenche os campos; host/IP, usuário, porta, caminho e charset também possuem sugestões de autocomplete. **Há três históricos separados**: conexões do banco, credenciais SSH e credenciais de proxy. No modal SSH/Proxy, cada salto possui autocomplete de host, porta, usuário e **caminho da chave privada**, com dropdown de credenciais SSH anteriormente validadas; o proxy possui autocomplete de host, porta, usuário e dropdown exclusivo. As senhas **não** aparecem nas sugestões. São restauradas apenas ao selecionar uma credencial salva ou quando tipo de autenticação, host, porta, usuário e caminho da chave (quando aplicável) coincidirem de forma exata, sem substituir uma senha já digitada. O campo de senha continua mascarado.

Os caminhos de bibliotecas externas também são lembrados **por tipo de cliente**, evitando sugerir um diretório Oracle no campo do Firebird: `firebird` (`fbclient.dll` / `.so` / `.dylib`), `oracle` (diretório do Instant Client), `sqlserver_odbc` (nome de driver ODBC legado) e `ssh_key` (arquivo de chave privada). Todos ficam **dentro do SQLCipher**, mas são caminhos, não o conteúdo das DLLs ou das chaves. Caminhos Firebird/Oracle podem ser memorizados ao selecionar o arquivo/diretório; os demais perfis, depois da conexão bem-sucedida. Clientes sem parâmetro de biblioteca nativa no driver não recebem campo artificial. Em Configurações, a opção **Apagar histórico salvo** limpa os três históricos e os caminhos lembrados.

**Correção crítica D03, dezembro de 2026:** um erro de chave incorreta **jamais** implica corrupção. A aplicação não substitui nem põe em quarentena o `config.db` em uma abertura malsucedida. O verificador externo `config.db.keycheck` é escrito SOMENTE após autenticação do SQLCipher e não contém senha nem chave; se não existir em cofres antigos, a regra é preservar e impedir recuperação automática. Se existir mas não corresponder ao cofre, a abertura falha conservadoramente. **Somente quando a identidade da chave é confirmada** pode haver recuperação controlada, mediante confirmação explícita no botão da tela Conexão. Essa operação mantém o antigo em `config.db.corrupt-*` e cria outro cofre. Sem verificador validado ou com chave errada, o botão não altera nada. Ao fazer backup, preserve tanto `config.db` quanto `config.db.keycheck`, além das credenciais no cofre nativo necessárias à abertura. Não faça testes destrutivos no perfil real. Não há fallback para JSON ou SQLite plaintext nem proteção contra malware que domine a sessão do usuário autenticado.

**Segurança adicional:** credenciais do banco, SSH e proxy são vinculadas à identidade de host/porta/usuário/autenticação e invalidadas na troca; o backend valida a vinculação antes de usar a senha. Erros de dependências são convertidos em mensagens fixas e códigos SQLSTATE validados, jamais texto cru. Dicionários livres `options` de perfis passam a ser criptografados como bloco completo com Fernet por domínio; registros antigos são reendurecidos depois de aberta a base com sucesso. `repr(Profile)` e `repr(SecretBinding)` omitem segredos. O fallback ODBC só é considerado para indícios inequívocos de TDS, não falhas TLS genéricas. Exportações tabulares validam o valor final após escape e são publicadas atomicamente, sem sobrescrever arquivo anterior em caso de erro.

**Atenção:** CSVs, planilhas, relatórios, SQL e prompts exportados são arquivos normais, **não protegidos pelo cofre**. Revise conteúdos sensíveis antes de compartilhá-los. Os arquivos de configuração não são incluídos no ZIP do projeto.

## Conexão, proxy e SSH encadeado

A tela **1 · Conexão** tem botão **SSH / Proxy (múltiplos saltos)**:

- Acesso direto, proxy HTTP CONNECT, SOCKS4 ou SOCKS5, com usuário/senha quando aplicável.
- Zero a oito saltos SSH sequenciais; autenticação por senha, chave privada com passphrase ou agente SSH, incluindo proxy antes do primeiro salto.
- **Testar proxy:** testa SOCKS4/SOCKS5/HTTP CONNECT conectando por TCP até o primeiro salto SSH ou até o host do SGBD. Verifica negociação/autorização do proxy, mas não autentica no banco.
- **Testar salto N:** testa autenticação SSH de todos os saltos 1..N com credenciais da edição corrente, sem alterar nem salvar a configuração. Cada botão mostra status individual. Não executa SQL nem prova acesso do último salto ao banco.
- Por padrão, valida chave pública do servidor SSH pelo `known_hosts`. Existe opção explícita e **insegura** para aceitar chave de host desconhecida.
- O host/IP e a porta do banco permanecem sendo o **destino visto do último salto**; o programa cria um listener local só em `127.0.0.1`, porta dinâmica, e o fecha com a conexão DB-API.
- A mesma rota funciona na descoberta administrativa de bancos, conexão final, inventário e probes preliminares. SQLite e Firebird embarcado não usam túnel TCP.

TLS do SGBD continua independente do SSH. SQL Server com TLS e certificado validado pode exigir atenção ao nome DNS quando o driver enxerga `127.0.0.1` pelo encaminhamento. A validação do certificado permanece ativa. A autenticação integrada do Windows através do loopback pode exigir configuração de SPN/Kerberos.

## Explorar, exportar e IA

A navegação tem duas telas: **1 · Conexão** e **2 · Explorar**. Em Explorar ficam `Consultar`, `Inventariar todos`, `Exportar inventários` e `Prompt para IA`. Exportação e prompts são modais, sem terceira guia.

Os sete inventários são banco, tabelas/colunas, views, índices, FKs, contagens exatas e rotinas. **Inventariar todos** pergunta Sim/Não para contagens exatas; **Exportar > TODOS** exige as sete categorias completas, inclusive contagens. Antes de exportar, uma janela pergunta se quer **usar o inventário já carregado** ou **reconectar e consultar novamente**. O primeiro modo não abre conexão e não completa inventários ausentes: caso falte uma categoria, avisa e recusa um relatório chamado completo. O segundo realiza novas leituras em novas conexões e confirma contagens exatas. Ao atualizar vários inventários, só substitui os resultados visíveis após todos terem sido coletados com sucesso; em caso de cancelamento ou erro, preserva os dados antigos. Os snapshots de categorias podem ocorrer em instantes diferentes, não são uma transação global. Exportação nunca contém os registros operacionais das tabelas (CSVs de dados de relatório).

**Tamanho da grade:** na tela Explorar há seletor de 10, 25, 30, 50, 100, 200 ou 500 registros por página. O valor padrão é configurável em **Configurações** e guardado no cofre SQLCipher; o número visível altera somente a paginação, jamais a quantidade de registros exportados.

**Metadados enriquecidos:** `CharsetBanco`, `CollationBanco`, `CharsetTabela`, `CollationTabela`, `CharsetColuna`, `CollationColuna`, `ComentarioSchema`, `ComentarioTabela` e `ComentarioColuna` aparecem no inventário de tabelas/views conforme o suporte real do catálogo. Índices, FKs e rotinas expõem `ComentarioIndice`, `ComentarioForeignKey` e `ComentarioObjeto`. Contagens não recebem comentários. PostgreSQL inclui comentários de banco, schema e índice; MySQL/MariaDB obtêm comentário de rotina de INFORMATION_SCHEMA.ROUTINES e índice de STATISTICS; SQL Server utiliza propriedades estendidas, Firebird RDB$DESCRIPTION, Db2 SYSCAT.*.REMARKS, Oracle ALL_*_COMMENTS para tabelas/views/colunas. SQLite não armazena comentários estruturados em catálogo. Em SGBDs sem collation/charset próprio de tabela/coluna, esses campos ficam **NULL**, não é aplicado um valor implícito presumido. Exemplo: SQL Server não tem collation própria da tabela; Oracle 11g não tem collation declarada por coluna. Para Oracle `NLS_SORT` é emitido separadamente, sem ser rotulado falsamente de collation do banco.

Nos **CSVs e planilhas**, dados ausentes são escritos literalmente `NULL`. Em **JSON**, ficam `null` nativo; em XML, são indicados por `nulo="true"`. A aplicação mantém `None` internamente; isto preserva a distinção técnica entre ausência de metadado e valor concreto.

**Self-contained** gera um documento único **Markdown, TXT ou SQL documental**: contexto de engenharia reversa e fonte integral disponível de views, triggers, procedures e functions, sem exigir Base64 nem ZIP. Há também CSV/XLSX/ODS/JSON/XML e arquivos `.sql` individuais de rotinas com manifesto de integridade. Metadados podem ser armazenados criptografados no cofre, se habilitado.

**Prompts:** a Etapa 1 permanece fixa e neutra: identificar e mapear o banco sem pressupor ERP nem produzir importação antes de validar evidências. Em Configurações há quantas etapas personalizadas forem necessárias; é possível adicionar, editar, remover e reorganizar, inclusive colocar seu próprio contrato de galeria. O modal `Prompt para IA` mostra todas as etapas, sem guias, para copiar separadamente. Prompts customizados não entram automaticamente em exportações técnicas da Etapa 1.

## Validação e limites

- **97 testes automatizados aprovados nesta atualização**, incluindo HKDF e chaves distintas, segregação de credenciais, migração de cofre legado com simulador SQLCipher, restauração após falha no rekey, caminhos nativos e contratos de autocomplete; além dos testes anteriores de SQLite, catálogos e rotas.
- O teste do cofre usa **simuladores SQLCipher** para verificar persistência, recuperação, mudança de chave, segregação de domínios e proteção Fernet, **não criptografia real das páginas SQLCipher**. A criptografia SQLCipher real e o cofre nativo dependem das bibliotecas/plataformas finais.
- Os testes automatizados cobrem a negociação de proxy com sockets simulados e a autenticação por salto com sessões simuladas. A matriz de homologação registra a execução de SQLCipher, Credential Manager, Flet, WiX e LocalDB no Windows, além dos cenários que exigem outros ambientes. [Matriz de homologação](docs/HOMOLOGACAO_NEUTRALIZACAO.md)
- A instalação online dos módulos necessários para essa validação foi bloqueada por DNS do ambiente de testes. O `requirements.txt` está preparado para instalação na máquina destino com acesso ao repositório de pacotes.

Os inventários são apenas leitura. `COUNT(*)` exato pode ser caro e deve ser confirmado antes de executado em produção.

## Escopo de schemas e correção Oracle 11g–23ai (06/12/2026)

Na tela **Explorar**, quando conectado a Oracle, SQL Server, PostgreSQL,
MySQL ou MariaDB, o usuário pode escolher um schema/proprietário ou consultar
os schemas de aplicação visíveis (filtro padrão) ou **todos os schemas visíveis**,
incluindo objetos internos quando disponíveis. Os filtros são aplicados
**diretamente às consultas de catálogos e às contagens**, e não só à grade.
Ao mudar a seleção, a aplicação descarta o cache desse escopo, de modo que
não mistura exportações de schemas diferentes. A seleção também vale para
reconexão/atualização dos inventários. O documento self-contained registra
`schema_scope` nos metadados de captura.

No Oracle, o serviço `ORCL23PDB1` é a PDB/banco; o schema é o **OWNER** dos
objetos. O assistente usa as views `ALL_*`, que exibem os objetos visíveis à
sessão sem pressupor grants em `DBA_*`. Visibilidade no catálogo **não garante**
permissão de `SELECT COUNT(*)` em cada tabela: erros individuais de contagem
são apresentados no inventário. A opção todos, incluindo schemas internos,
pode recuperar grandes volumes, especialmente ao conectar como `SYSTEM`.

Corrigido Oracle: `ALL_TAB_COLS.DATA_DEFAULT_LENGTH` não existe; o nome correto
é `ALL_TAB_COLS.DEFAULT_LENGTH`. O alias `ComprimentoDefault` é preservado.
Para `CollationColuna`, testa suporte no próprio servidor (`COLLATION` existe
no Oracle 12.2+); no Oracle 11g ou sem acesso ao recurso, retorna `NULL`.
`ComentarioSchema`, `CollationTabela` e outros conceitos não disponíveis no
catálogo padrão continuam `NULL`, sem inventar equivalências.

Se o Oracle retornar erro, a interface informa códigos estruturados como
`ORA-00904`, sem publicar mensagens brutas dos drivers que possam conter
credenciais. Um roteiro somente leitura está em
`sql/Oracle_11g_23ai_Diagnostico_Catalogo_Schemas.sql`.

### Limite da homologação

Os testes automatizados de escopo e os testes SQLite não substituem uma conexão
real ao Oracle, SQL Server, MySQL ou PostgreSQL. Para homologar esta alteração
no `ORCL23PDB1`, escolha primeiro um OWNER não sistêmico e valide as sete
categorias; só use a opção incluindo objetos internos se houver necessidade.
