# DBRE 1.3.0 · relatório consolidado de continuidade

**Registro da homologação técnica parcial conduzida pelo Codex.** O PR #1 foi posteriormente integrado à main após autorização expressa do mantenedor, validação manual dos drivers e correção de caminhos longos no Windows (5849811). A Apache-2.0 do código original foi posteriormente formalizada. Os resultados e pendências da rodada original são preservados abaixo. A distribuição de binários está bloqueada até a comprovação de titularidade e termos do código e dos ativos, os direitos sobre o runtime Visual C++ e a entrega de avisos e fontes correspondentes de bibliotecas embarcadas e componentes WiX.

## Resultados

| Área | Evidência |
| --- | --- |
| Integridade do Git | Cinco commits próprios e dois da main na abertura do trabalho. A main foi incorporada à branch por merge, preservando o histórico e os documentos legais. |
| Windows e núcleo | 194 testes automatizados aprovados. Núcleo limpo em CPython 3.14.0 AMD64, Flet 1.1.4 e SQLCipher 4.20.0. O ambiente de desenvolvimento contém os dez grupos opcionais. |
| Drivers | Download e primeira importação dos dez grupos executados no Windows. Nova conexão MySQL real no processo que começou sem PyMySQL. |
| SGBDs | LocalDB 2025, PostgreSQL 18.6, MySQL 8.4.13, MariaDB 11.8.6, Firebird 1.5/2.0/2.1/2.5/3/4/5, Oracle Free Lite em Thin e Thick, SQLite e SQLCipher. O cliente IBM Db2 foi carregado sem uma instância de servidor. [Matriz por versão e cenário](MATRIZ_TESTES_SGBDS.md) |
| Transporte | HTTP CONNECT, SOCKS4 com e sem identificador e SOCKS5 com e sem autenticação. PySocks e TCP reais em loopback com pares de teste. SSH com um salto por senha e dois saltos com chave protegida por passphrase e verificação de host. |
| Cofre | Prova real 1.2.1 → 1.3.0, hashes e credenciais preservados, 25 cenários do runner nativo e cinco do runner de históricos. |
| Flet | Cliente desktop Windows e sessões automatizadas. [Evidências Flet](RELATORIO_HOMOLOGACAO_FLET.md). |
| Build e MSI | Executável Windows x64, wheel e dois MSIs privados. ICE e verificação dos 1.816 arquivos de cada CAB. O MSI final passou a instalação visual individual, notas, abertura do aplicativo e remoção. O ciclo global e o isolamento de duas contas durante o upgrade também passaram. [Relatório MSI](RELATORIO_HOMOLOGACAO_MSI.md) |
| Outras plataformas | 194 testes aprovados no WSL AlmaLinux 10.3 com CPython 3.12.16. PostgreSQL real e FDB carregado no mesmo processo após a instalação. O último ambiente gráfico, com CPython 3.14.10 e Flet 1.1.4, parou na ausência de `libsecret-1.so.0`. Build nativo Linux pendente. macOS ficou em análise estática. |
| Licenciamento | [Relatório e matriz de redistribuição](RELATORIO_LICENCIAMENTO.md), com acervo da 1.2.1 preservado e SBOM da 1.3.0 separado. |

Os defeitos corrigidos incluíram a quebra do auditor, alterações nos textos legais, falsos positivos para recursos SQL e HTTP, instalação antes da conferência de dependências e incompatibilidade entre MSAL e cryptography. A interface passou a diagnosticar falhas e permitir cancelamento. Os catálogos voltaram a carregar as FKs visíveis em contas MariaDB com permissões mínimas e passaram a preservar as fontes das rotinas e identificadores legados no Firebird. O instalador ganhou leitura das notas de versão dentro do assistente, após o Windows limpo pedir uma associação para TXT.

## Evidências por área

- [Instalação e carregamento de drivers](RELATORIO_DRIVERS_SOB_DEMANDA.md)
- [Segurança](RELATORIO_SEGURANCA_DRIVERS.md)
- [Isolamento entre usuários](RELATORIO_ISOLAMENTO_USUARIOS.md)
- [Retrocompatibilidade](RELATORIO_RETROCOMPATIBILIDADE.md)
- [Resultados consolidados e hashes](inventarios/homologacao-dbre-1.3.0.json)
- [Inventários e cinco SBOMs CycloneDX 1.6](DEPENDENCIAS_RUNTIME_BUILD.md)

## Ponto de retomada

O trabalho foi interrompido a pedido do responsável. A branch é `feat/drivers-on-demand-help`, com a main `44b25c3` integrada. O runtime compilado corresponde a `7b22c62` e o MSI com notas incorporadas a `95ca292`. Os logs, capturas, caminhos dos artefatos e hashes completos estão no índice privado `.local/dbre-130/EVIDENCIAS.md` e no JSON acima. A produção e o cofre pessoal ficaram intocados.

1. Faça `git fetch origin` e confirme a branch do PR #1. Use as evidências gravadas para os cenários aprovados. Reabra ensaios aprovados se uma mudança posterior afetar o código, o artefato ou o cenário coberto.
2. No Linux descartável `DBRELinux130`, o venv em `/var/tmp/dbre130-desktop/venv` passou `pip check`. Com nova autorização para instalações, resolva `libsecret-1.so.0` com o pacote `libsecret` da AlmaLinux e execute somente a fase `start` de `.local/dbre-130/linux-desktop-lab.sh` nessa distribuição. O SDK Flutter 3.47.9 Linux x64 já está em `.local/dbre-130`, com SHA-256 conferido no manifesto oficial. As fases `sdk` e `build` desse roteiro retomam a compilação depois de instalar a cadeia nativa indicada no Flet. [Build Linux do Flet](https://flet.dev/docs/publish/linux/)
3. Para os bancos, use a [matriz de SGBDs](MATRIZ_TESTES_SGBDS.md) para retomar somente os cenários pendentes. Prioridades incluem o servidor IBM Db2 com aceite próprio da IBM, SQL Server legado e TCP, e permissões e TLS nas combinações ainda sem prova. A rodada adicional do Sandbox foi encerrada conforme solicitado. A repetição do upgrade individual e do aceite silencioso no MSI final ficou incompleta. Duas instalações individuais em contas separadas ficaram sem execução.
4. O merge foi autorizado posteriormente pelo mantenedor. Os cenários não executados permanecem registrados. Para liberar publicação, feche titularidade, CRT, avisos e fontes correspondentes e WiX/OSMF conforme a [matriz de redistribuição](MATRIZ_REDISTRIBUICAO.md). A barreira jurídica segue bloqueada para os hashes locais. A formalização Apache-2.0 foi autorizada posteriormente; ela não encerra as demais pendências de redistribuição.
