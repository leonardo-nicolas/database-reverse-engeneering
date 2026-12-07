# Drivers Python sob demanda

O gerenciador resolve os requisitos dos wheels oficiais contra as bibliotecas já presentes e um catálogo versionado de dependências opcionais. A revisão mostra avisos originais, versões e SHA-256. O pip recebe arquivos locais e hashes explícitos, com resolução e acesso a índices desativados.

No Windows x64, o processo do núcleo iniciou sem os dez grupos. Em perfis descartáveis, obteve e importou Psycopg2, PySocks, oracledb, Paramiko, PyMySQL, Firebird Driver, FDB, pyodbc, mssql-python e ibm_db. Os ensaios incluíram extensões nativas e importação em thread de trabalho. Uma conexão ao MySQL de laboratório comprovou o uso do conector no processo que iniciou sem PyMySQL.

O wheel IBM Windows inclui um inicializador `.pth`. O gerenciador remove essa entrada do wheel exato validado e registra a pasta do CLI explicitamente antes da importação. Os dados do cofre sintético e do verificador mantiveram seus hashes durante os ensaios de instalação.

| Operação | Comportamento |
| --- | --- |
| Instalação | O grupo aparece após verificar os arquivos, registrar o consentimento e gravar o manifesto. |
| Ativação | A ABI, a integridade e as dependências entre grupos são verificadas. Um módulo novo pode ser importado no processo em execução. |
| Diagnóstico | A grade informa quando o driver está ausente, precisa de reparo ou falhou na importação. |
| Remoção e reparo | A remoção aguarda o fechamento das instâncias que carregaram o grupo. Reinstale pela grade. Quando um grupo fornece dependência compartilhada, remova primeiro os grupos dependentes indicados. |
| Atualização | A grade mostra a versão encontrada e a versão suportada segue o catálogo da aplicação. A substituição de uma versão carregada pode exigir reinício. |

Os oito grupos da primeira bateria levaram de 4,34 a 9,14 segundos por grupo entre resolução, download, instalação e primeira importação. O conjunto Microsoft levou 18,06 segundos em uma execução independente. Os tempos se referem ao ambiente e à rede do laboratório.

Os dez grupos também foram ativados juntos depois da reabertura do aplicativo. Na validação do auxiliar, os arquivos oficiais CPython 3.14.10 e pip 26.3 foram conferidos e executados em subprocesso em duas chamadas, incluindo reutilização do cache original. O runner simulou apenas a ausência de um executável Python no sistema nessa prova dirigida. Os tempos de importação e o custo da leitura e verificação estão no [relatório Flet](RELATORIO_HOMOLOGACAO_FLET.md).

Em AlmaLinux 10.3 no WSL, o FDB estava ausente no início. Download, instalação com o auxiliar executável local e primeira importação no mesmo processo foram concluídos em 1,517 s. O ensaio usou CPython 3.12.16 e um perfil temporário.
