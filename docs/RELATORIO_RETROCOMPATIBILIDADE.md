# Retrocompatibilidade e cofre SQLCipher

O runner usou as fontes 1.2.1 para criar um cofre temporário. O DBRE 1.3.0 abriu o mesmo cofre com SQLCipher e Windows Credential Manager. Foram preservados os hashes do banco e do verificador, a chave-mestra, o histórico cifrado, as credenciais de banco, SSH e proxy, as preferências, os prompts e o cache. A restauração do backup portátil aplicou o item uma vez e retornou zero novos itens nas duas repetições.

| Prova | Resultado |
| --- | --- |
| Cofre nativo | 25 cenários aprovados no runner com SQLCipher real e credenciais descartáveis do Windows. |
| Históricos salvos | Cinco cenários aprovados em sessões Flet automatizadas com SQLCipher e WinVaultKeyring. Houve reabertura em outro processo. |
| Backup portátil atual e extensão legada | Cobertura na suíte Windows. [Formatos compatíveis](COMPATIBILIDADE_LEGADA.md) |
| Instalação de drivers | O banco e o verificador sintéticos mantiveram seus hashes no ensaio. |
| Windows Sandbox | [Relatório MSI](RELATORIO_HOMOLOGACAO_MSI.md). |

Os ensaios usaram cofres e credenciais de laboratório. Os identificadores criptográficos existentes foram preservados.
