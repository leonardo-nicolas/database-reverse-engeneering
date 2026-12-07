# Matriz de SGBDs do DBRE 1.3.0

Foram usados servidores e bancos descartáveis. A matriz distingue o carregamento do driver da conexão ao servidor.

| SGBD e versão | Ensaio real | Pendente |
| --- | --- | --- |
| SQL Server 2025 LocalDB 17.0.4025.3 | mssql-python pelo alias, NTLM e Named pipe. pyodbc com ODBC 18 pelo alias e com ODBC 17 pelo alias na configuração documentada pelo runner. Catálogos, rotinas, cancelamento e exportação. | Pipe explícito retorna `08001`, código nativo `20`. ODBC 17 com criptografia explícita falhou no alias. TCP, login SQL e versões 2008 R2, 2012, 2016, 2019 e 2022. |
| PostgreSQL 18.6 | Cluster WSL. psycopg2/libpq, SCRAM, TLS `verify-full`, Unicode, descoberta por privilégio CONNECT, schemas restritos, tabelas, views, FKs, índices, função e contagem. | Outras versões e cobertura individual de todos os objetos e papéis. |
| MySQL 8.4.13 | PyMySQL obtido e usado em conexão real no mesmo processo do núcleo. ZIP em loopback, usuário restrito, Unicode, collation, descoberta, FKs, contagem, XLSX e TLS negociado. | Verificação explícita de CA e identidade e matriz de permissões sobre rotinas. |
| MariaDB 11.8.6 | PyMySQL, Unicode, collation, descoberta, TLS negociado, papel com leitura negada, FKs, índices, contagem e XLSX. | Verificação explícita de CA e identidade e testes completos de permissões sobre rotinas. |
| Firebird 1.5.6, 2.0.7 e 2.1.7 | Servidores descartáveis Windows em loopback. FDB e cliente 2.5.9 x64, autenticação de laboratório, `UNICODE_FSS` na 1.5 e `UTF8` na 2.0/2.1. Generators, chaves estrangeiras, identificadores longos, tabelas, views, índices, código de procedures e triggers e contagem exata. | Os ensaios usaram uma conta administrativa sintética. Permissões restritas e autenticação em instalação externa permanecem pendentes. |
| Firebird 2.5.9, 3.0.13, 4.0.6 e 5.0.3 | Windows x64 em modo embarcado. FDB com `fbembed` para 2.5 e Firebird Driver com `fbclient` para 3 a 5. Unicode, view, índice, procedure, trigger e contagem. | Servidor remoto, autenticação e matriz de privilégios para estas versões. |
| Oracle AI Database 26ai Free Lite 23.26.4.0.0 | oracledb 3.4.2 Thin e Thick no Windows, com Oracle Instant Client Basic Light 23.26.4 em Thick. Service Name `FREEPDB1`, SID `FREE`, autenticação e schemas com conta restrita, Unicode, tabelas, views, índices, FK, funções, procedures, package e contagem exata. Trigger e sequence visíveis nos catálogos do servidor. | Oracle 11g, 19c, 23ai e TCPS. A consulta de fontes do DBRE retornou procedure, função e package, enquanto a presença do trigger foi verificada separadamente em `ALL_TRIGGERS`. |
| IBM Db2 LUW | Wheel ibm_db 3.4.0 e CLI carregados no mesmo processo. A instalação descartou a entrada de inicialização automática identificada no wheel verificado. | Servidor Db2, TLS/GSKit em conexão, catálogos, privilégios e exportação. A imagem Community exige aceite próprio da licença IBM. |
| SQLite | Arquivos descartáveis, Unicode, views, índices, triggers, constraints, colunas geradas e exportações. | Matriz dos instaladores para todas as plataformas. |
| SQLCipher Community 4.20.0 | Motor real, cofre cifrado, credenciais descartáveis e prova de retrocompatibilidade 1.2.1 → 1.3.0. | Roteiro visual completo da preservação de dados durante a atualização MSI. |

A consulta de chaves estrangeiras no MySQL e MariaDB preserva as linhas visíveis de `KEY_COLUMN_USAGE` quando a conta tem acesso restrito a `REFERENTIAL_CONSTRAINTS`. As ações de atualização e exclusão ficam vazias quando o segundo catálogo não fornece esses valores.

O runner LocalDB inclui duas verificações de classificação com falhas injetadas. Essas verificações ficam separadas dos ensaios de conexão real.

O Oracle foi executado a partir de imagem oficial, com digest fixado e conferência de todos os blobs, em um contêiner descartável sem rota de rede externa. Cada modo do driver passou pelo mesmo banco sintético via loopback, com processos distintos para respeitar a escolha inicial entre Thin e Thick. O servidor confirmou a ausência de permissão de escrita com `ORA-41900`. [Oracle Container Registry](https://container-registry.oracle.com/) · [Erro ORA-41900](https://docs.oracle.com/en/error-help/db/ora-41900/)

O `fbembed` 2.1.7 x64 não exporta `fb_shutdown_callback`, exigido pelo FDB 2.0.4. O cenário do servidor 2.1 usou o cliente 2.5.9. A consulta de rotinas do FDB passou a recuperar o conteúdo original de procedures e triggers em duas consultas. O catálogo legado passou a projetar identificadores em VARCHAR para preservar nomes longos retornados em `UNICODE_FSS`. [Pacotes Firebird 1.5](https://firebirdsql.org/en/firebird-1-5/) · [Firebird 2.0](https://firebirdsql.org/en/firebird-2-0/) · [Firebird 2.1](https://firebirdsql.org/en/firebird-2-1/)
