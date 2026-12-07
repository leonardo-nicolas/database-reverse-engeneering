# Segurança dos drivers opcionais

- O catálogo limita distribuições e versões transitivas. Os requisitos são lidos após verificar o SHA-256. Dependências por URL direta, pacotes fora do catálogo e conflitos com bibliotecas presentes são bloqueados.
- As requisições usam HTTPS, hosts oficiais exatos, limites de tamanho e timeouts. O cliente de download ignora proxy, `netrc` e certificados herdados. A preparação não executa pip online nem processos de build.
- O pip roda em subprocesso com `-I -S`, arquivos locais, `--require-hashes`, `--no-index` e `--no-deps`. O auxiliar guarda os arquivos originais e valida os hashes antes de usar uma cópia local.
- A verificação rejeita entradas ambíguas, links, nomes reservados, fluxos alternativos e arquivos de inicialização. O nome, a versão, a tag e possíveis colisões de arquivos e módulos são conferidos.
- As travas são mantidas pelo sistema operacional. A trava de cada grupo impede apagar código em uso por outra instância. O diretório é por usuário e por ABI. A ativação verifica a ACL no Windows e proprietário e permissões no POSIX. Processos elevados não ativam grupos do perfil.

O SHA-256 do índice prova correspondência com os metadados do serviço. A atestação editorial de origem é uma verificação independente. [Especificação do índice Python](https://packaging.python.org/en/latest/specifications/simple-repository-api/) · [CPython 3.14.10](https://www.python.org/downloads/release/python-31410/)

Os testes defensivos cobrem caminhos ambíguos, hashes, inicialização automática, distribuição fora do catálogo, conflito com o núcleo, travas e consentimento. Os casos usam dados inertes. A auditoria de publicação cobre wheel aninhado, extensão divergente, nomes privados e material sintético de autenticação.

Oito ensaios de rede confirmaram a rejeição de certificado local não confiável, o 404 no índice oficial, a limpeza após hash incorreto e cancelamento, o timeout diante de um servidor lento, a limpeza de transferência truncada, a recusa de conexão TCP e a falha de resolução de um nome reservado `.invalid`. O runner controlou o destino de loopback, o prazo do cenário lento, o hash esperado e o sinal de cancelamento. A prova de DNS cobriu uma falha real de resolução em um nome reservado. A infraestrutura de DNS e proxy do usuário foi preservada.

A medição com os dez grupos descobriu uma colisão entre um nome importável do wheel Microsoft e o script de medição privado. A ativação recusou o grupo e preservou os demais. Ao executar o script com o diretório do laboratório fora do caminho de busca, a verificação e as importações passaram.

O candidato empacotado inicialmente recusou o Paramiko porque o pip instalou os launchers de Invoke em um diretório `bin` homônimo do núcleo. A verificação agora permite `bin` ou `Scripts` quando contêm somente arquivos que o importador Python não carrega. A regressão mantém o bloqueio para módulos e subdiretórios. Psycopg2, Paramiko, oracledb e ibm_db carregaram após instalação offline usando o CPython embeddable e as dependências efetivas do payload.

Uma prova com dois processos Windows confirmou a aquisição exclusiva da trava, a recusa da segunda instalação e a liberação da trava pelo sistema após o encerramento do primeiro processo. A árvore parcial permaneceu fora dos grupos disponíveis. O PySocks oficial instalou e carregou depois da tentativa interrompida. No cenário em que o subprocesso de instalação foi encerrado, o processo principal removeu sua árvore de trabalho. O runner também injetou `ENOSPC` e confirmou a limpeza da preparação que recebeu essa falha.

A interrupção forçada do processo principal deixou um diretório temporário de download no perfil descartável. A tentativa seguinte pôde instalar normalmente. A recuperação automática de espaço de tentativas abandonadas e o ensaio de falta de espaço real permanecem pendentes. A conta proprietária e os administradores permanecem dentro da fronteira de confiança do perfil. O manifesto detecta divergências de conteúdo local, e a conta proprietária mantém acesso aos próprios arquivos e ao manifesto.
