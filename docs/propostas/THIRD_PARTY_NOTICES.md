# Avisos de terceiros do DBRE 1.2.1

**Proposta para revisão.** Este arquivo descreve o artefato Windows auditado. As licenças de terceiros se aplicam aos respectivos componentes. A licença do código original do DBRE está pendente de autorização.

## Textos e atribuições

- Os textos originais preservados, com versão e SHA-256, constam no [acervo de licenças](../../licenses/README.md). A [matriz](../MATRIZ_REDISTRIBUICAO.md) indica onde o texto acompanha o pacote instalado e onde precisou ser recuperado em fonte oficial.
- O aplicativo embarca CPython e componentes de Flutter e Dart. Preserve os avisos do CPython, os avisos produzidos pelo Flutter e os avisos específicos dos plugins e das fontes gráficas. [Inventário nativo](../INVENTARIO_COMPONENTES_NATIVOS.md)
- A extensão Python de SQLCipher e o motor SQLCipher Community têm termos próprios. Disponibilize a atribuição da Zetetic e o texto correspondente na interface ou em material acessível por ela. Preserve os avisos das bibliotecas criptográficas compatíveis com as versões efetivamente usadas. [Zetetic](https://www.zetetic.net/sqlcipher/license/)
- Paramiko e Psycopg usam licenças LGPL com termos distintos. A exceção de ligação com OpenSSL pertence ao Psycopg. O conjunto de certificados do Certifi está sob MPL-2.0. Acompanhe os avisos com os caminhos para as fontes correspondentes e as instruções previstas na [auditoria](../RELATORIO_LICENCIAMENTO.md).
- Os componentes Microsoft e IBM identificados no binário Windows têm condições de redistribuição próprias. O instalador também contém código WiX Util. Registre os termos aplicáveis, as evidências de origem e o código correspondente à ação personalizada antes da entrega.

Na release, a lista deve mencionar somente os componentes distribuídos naquele perfil. O SBOM identifica ferramentas e pacotes de desenvolvimento separadamente. Os textos upstream devem acompanhar a distribuição pertinente, com atribuições, exceções e disclaimers completos.
