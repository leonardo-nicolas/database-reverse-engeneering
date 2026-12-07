# DBRE 1.3.0 — perfil de drivers sob demanda

Alteração para homologação, sem publicação de binários. A versão foi incrementada para não reutilizar o ProductCode do MSI 1.2.1.

## Arquitetura

- Núcleo: Flet, exportações, SQLCipher, cofre nativo, cryptography e demais requisitos essenciais.
- Opcionais: mssql-python (inclusive ODBC/Rust), pyodbc, PyMySQL, Psycopg2, FDB, Firebird Driver, Oracle Python, IBM Db2, Paramiko e PySocks.
- O usuário confirma o download, revisa os avisos dos wheels, confirma a instalação. pip roda em subprocesso e instala somente os wheels oficiais verificados, com versões de referência e restrições das dependências existentes. Não há execução de sdist, hooks de build ou scripts .pth.
- Componentes ficam separados por ABI e arquitetura no perfil. A primeira instalação ativa o diretório verificado e invalida caches. A grade apresenta a versão instalada, diagnóstico e remoção. Para reparar ou atualizar, remova o grupo e instale novamente a versão oferecida. Um grupo em uso fica marcado para remoção após todas as instâncias fecharem. Dependências compartilhadas exibem o grupo que precisa ser removido primeiro.
- No Windows CPython 3.14 embarcado sem executável Python, o auxiliar oficial Python 3.14.10 é obtido com SHA-256 fixo da página de release, e o pip 26.3 é obtido de PyPI com hash publicado. O auxiliar roda em subprocesso; a instalação não altera o Python do programa. Outros runtimes exigem executável Python e pip compatíveis.
- ODBC do sistema e Visual C++ continuam com instaladores oficiais. Oracle/Firebird continuam com o gerenciador nativo existente. A confirmação local não substitui termos que exijam aceite separado no fornecedor.
- A auditoria de privacidade bloqueia drivers opcionais dentro de payload. O acervo público de licenças já auditado, se presente em licenses/MANIFESTO.json, é lido por hash; os textos de referência são identificados como históricos. O relatório de licença deve ser regenerado para o novo artefato.

## Homologação recomendada

Em ambiente descartável com Python compatível, instale apenas requirements.txt para verificar o núcleo sem os drivers. Execute:

    python -B -m unittest discover -s tests -p test_optional_drivers.py -v
    python -B -I scripts/auditar_publicacao.py

Para a suíte completa que usa drivers de laboratório, após revisão de termos, instale também requirements-drivers.txt na venv de QA. Não use a venv completa como prova de instalação sob demanda.

A seguir, compile o perfil principal e execute o novo MSI 1.3.0 em Windows Sandbox com conta padrão, sem Python instalado. Verifique o auxiliar, os wheels, a tela de termos, o cancelamento, os hashes, o carregamento sem reinício e a disponibilidade após reabrir. Teste os SGBDs exclusivamente com bancos sintéticos e ambientes descartáveis. Teste conexão SQL Server moderna e fallback legado sem flexibilizar TLS; Oracle Thin e Thick; Firebird legado e moderno; PostgreSQL; MySQL/MariaDB; Db2; SSH/proxy; SQLite/SQLCipher. Confirme instalação global e individual, dois usuários e preservação do cofre. Teste corrupção do wheel/manifesto, falhas de rede, colisões, concorrência e caminhos redirecionados. Verifique as três guias da Ajuda e o conteúdo offline de cada modal.

Consulte os [resultados da homologação](RELATORIO_HOMOLOGACAO_DBRE_1_3_0.md) e a [evidência da primeira carga](RELATORIO_DRIVERS_SOB_DEMANDA.md). A distribuição permanece bloqueada enquanto os termos de CRT, avisos, fontes correspondentes e WiX estiverem pendentes. A licença Apache-2.0 do código original foi formalizada; a redistribuição dos binários continua condicionada às obrigações acima. A variante com licença sintética é exclusiva de laboratório.

## Solução de problemas

Use o diagnóstico da grade se um wheel compatível estiver indisponível, um cliente nativo faltar ou uma versão instalada entrar em conflito. Verifique a ABI, as permissões do perfil e a conectividade com Python.org e PyPI. No Windows, o gerenciador requer uma sessão sem elevação. Em Linux e macOS, a instalação sob demanda pode exigir um CPython executável da mesma ABI com pip. A verificação não herda os proxies ou certificados cadastrados para conexões de banco.
