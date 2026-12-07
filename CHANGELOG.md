# Alterações do DBRE

## 1.3.0 · em homologação

- Drivers de banco, SSH e proxy obtidos por perfil, com revisão de avisos, verificação SHA-256 e primeira ativação no processo em execução.
- Suporte aos launchers do pip nos perfis do aplicativo empacotado, com bloqueio de colisões de módulos importáveis.
- Ajuda Markdown, consulta de licenças e painel Sobre. As guias anteriores de Configurações permanecem disponíveis.
- Notas de versão exibidas no assistente MSI com o texto arquivado também na pasta da instalação.
- Staging e auditorias de payload e CAB independentes da venv completa. Barreira de redistribuição por artefato e SHA-256.
- Preservação dos objetos de chaves estrangeiras visíveis a contas com privilégios mínimos no MySQL/MariaDB.
- Correção dos catálogos de rotinas, identificadores em UNICODE_FSS e contagens para servidores Firebird antigos.
- MSI com nova identidade de produto na família existente e validação de preservação de dados em laboratório.

Consulte o [relatório de homologação](docs/RELATORIO_HOMOLOGACAO_DBRE_1_3_0.md) para os cenários comprovados e pendentes.
