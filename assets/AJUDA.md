# Ajuda do DBRE

O **Database Reverse Engineering Assistant** inventaria bancos de dados por meio de consultas de catálogo, predominantemente de leitura. Utilize credenciais autorizadas e com permissões mínimas.

## Primeiros passos

1. Escolha o SGBD e informe o servidor, porta, autenticação e banco.
2. Se o módulo Python ainda não existir, abra **Configurações → Drivers Python**, escolha o componente e prepare o download.
3. Revise as licenças, avisos e termos dos wheels. Confirme somente se concordar com as condições aplicáveis ao seu uso.
4. O DBRE obtém wheels diretamente do PyPI e os instala no perfil atual. Após a primeira instalação bem-sucedida, retorne à conexão e tente novamente.
5. Para SQL Server, MySQL, MariaDB e PostgreSQL, liste os bancos acessíveis quando solicitado. Conecte ao banco selecionado. Para outros motores, informe o banco ou serviço conforme o driver.
6. Escolha schemas, inventários e exportações. Contagens exatas podem ser pesadas; execute em horário adequado.

## Drivers e clientes nativos

| Banco ou função | Módulo Python sob demanda | Observação |
| --- | --- | --- |
| SQL Server | mssql-python | ODBC e runtime Rust fazem parte do conjunto oficial do fornecedor. |
| SQL Server legado | pyodbc | ODBC 17/18 deve estar instalado pelo fornecedor. O fallback continua restrito à regra existente de protocolo e versão. |
| MySQL / MariaDB | PyMySQL | Cliente Python. |
| PostgreSQL | psycopg2-binary | Wheel com cliente nativo; avisos acompanham o download. |
| Firebird 1–2.5 | fdb | Selecione fbclient compatível. |
| Firebird 3+ | firebird-driver | Selecione fbclient compatível. |
| Oracle | oracledb | Thin ou Thick; Oracle legado pode exigir Instant Client. |
| IBM Db2 | ibm_db | CLI obtido com o wheel oficial no perfil do usuário. |
| SQLite / SQLCipher | Núcleo | Não é necessário baixar driver separado. |
| SSH e proxy | Paramiko / PySocks | Instale quando utilizar a rota correspondente. |

O gerenciador não modifica os arquivos do programa nem o cofre. No Windows, os módulos ficam em LocalAppData/AssistenteEngenhariaReversa/drivers_python, separados por ABI e arquitetura. Cada usuário instala os seus próprios componentes, mesmo com instalação global do DBRE. O primeiro uso pode obter um auxiliar Python/pip oficial. Os clientes de sistema ODBC e Visual C++ continuam sujeitos à instalação e aos termos oficiais.

A primeira carga dos módulos Python não exige reiniciar. Troca de versões ou de clientes nativos já carregados pode exigir reinício; não é seguro descarregar DLLs de um processo em uso. A guia Atualizações mantém o gerenciamento existente de Oracle Instant Client e Firebird. Em Linux/macOS, pode ser necessário um Python executável com pip e a mesma ABI do aplicativo.

Para reparar um driver gerenciado, use **Remover** na grade. Feche todas as instâncias se a interface indicar reinício pendente e então use **Obter driver oficial**. A remoção de uma dependência compartilhada exige remover primeiro os componentes que a utilizam.

## Conexões e segurança

O cofre SQLCipher guarda configurações e históricos por usuário. Não compartilhe arquivos do cofre, chaves ou credenciais. Configure SSH/proxy quando necessário, sem desabilitar verificações de identidade e TLS indiscriminadamente.

**Configurações → Backup** permite exportar apenas configurações públicas revisadas. Drivers, credenciais e clientes nativos não integram esse backup.

## Inventários e IA

Exporte os inventários de estrutura em formatos disponíveis na aplicação. Revise dados e rotinas antes de compartilhá-los com terceiros ou ferramentas de IA. Utilize somente ambientes e dados autorizados.

Em um banco SQLite descartável, este comando lista as tabelas e visualizações do arquivo atual.

```sql
SELECT name, type FROM sqlite_schema WHERE type IN ('table', 'view');
```

## Licenças e Sobre

Na guia **Licenças de terceiros**, filtre os componentes por nome, versão, origem ou licença. O botão Textos abre outro diálogo com os documentos originais disponíveis. Uma entrada sem textos locais requer consulta ao fornecedor. A guia **Sobre** mostra a versão, autoria e repositório GitHub.

O [repositório do DBRE](https://github.com/leonardo-nicolas/database-reverse-engeneering) reúne a documentação técnica e os resultados de homologação.
