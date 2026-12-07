# Homologação da interface Flet

O cliente desktop Flet 1.1.4 abriu com cofre sintético no Windows. A barra exibiu Configurações seguida de Ajuda. As janelas examinadas mediram 1.436 × 913 px em tema escuro e 1.066 × 713 px em tema claro. O log interno registrou 0,576 s e 0,328 s nas respectivas sessões a partir da conexão do cliente.

| Item | Evidência |
| --- | --- |
| Ajuda | As três guias aparecem no desktop. O manual exibiu títulos, listas, tabela e Unicode. O conteúdo ultrapassa a área visível e pode ser rolado. |
| Licenças de terceiros | Grade real com 271 registros em 19 páginas, versão, origem, licença, situação e ação de textos. O modal original abriu como diálogo sobreposto e voltou à janela de Ajuda ao fechar. O acervo 1.2.1 aparece como referência histórica. |
| Sobre | Logotipo, nomes do aplicativo, DBRE 1.3.0, Leonardo Nicolas, link do GitHub, proposta Apache-2.0 e atribuição a Zetetic. |
| Configurações | As seis guias apareceram no desktop. A suíte e o runner de históricos verificam as guias, os históricos, os prompts e o backup. |
| Obtenção via interface | O fluxo ODBC Python exibiu confirmação inicial, progresso de preparação e revisão do wheel. Instalar ficou desabilitado antes do aceite. O cancelamento retornou à grade, exibiu a mensagem de conclusão e manteve os dez grupos ausentes. |

## Desempenho observado

O ensaio do desktop mediu dois processos Python com perfis descartáveis, um sem drivers e outro com os dez grupos no disco. O tempo parte da preparação da execução do cliente até a montagem da interface. O inventário foi medido em uma thread de trabalho e a memória se refere ao processo Python.

| Medida | Sem drivers | Dez grupos |
| --- | ---: | ---: |
| Inicialização | 3,26 s | 4,16 s |
| Ativação e hashes no primeiro acesso | 0,001 s | 4,39 s |
| Working set após a inicialização | 61,2 MiB | 61,9 MiB |
| Working set após imports | 61,2 MiB | 96,3 MiB |
| Três inventários de licenças | 3,62–5,25 s, 271 linhas | 6,79–8,31 s, 296 linhas |
| Dez atualizações do status | 0,85 s | 1,70 s |
| Armazenamento dos grupos | 0 | 157.480.957 bytes |

No perfil completo, o primeiro import por driver levou de 0,009 a 0,600 s após a ativação. Os três inventários e as dez atualizações mantiveram 339 handles do Windows e três threads Python depois dos imports. Uma colisão entre o nome do script privado de medição e um caminho do wheel Microsoft foi bloqueada. Com o diretório do script fora da busca de módulos, todos os dez grupos ativaram no mesmo perfil.

Uma rodada adicional no cliente desktop com os dez grupos abriu 12 inventários consecutivos de 296 entradas. Cada ciclo durou de 5,66 a 8,85 s. Houve três threads Python em todas as amostras, com 334 a 339 handles do processo e working set de 101,2 a 105,7 MiB durante os inventários. A medição final após dez consultas de status foi 106,5 MiB e 334 handles.

A matriz completa de DPI, o clique em todos os links e formatos de documentos e uma medição de longo prazo das conexões, DLLs e do processo Flutter permanecem pendentes.
