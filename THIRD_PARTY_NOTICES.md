# Licenças e avisos de terceiros

A licença Apache-2.0 do DBRE aplica-se ao trabalho original abrangido pelos direitos de seu titular. Não relicencia bibliotecas, drivers, runtimes, fontes, imagens ou outros materiais de terceiros. Os textos de cada fornecedor prevalecem para seu componente.

## Código-fonte e distribuição

- [Acervo legal e origem dos textos](licenses/README.md) e [manifesto de hashes](licenses/MANIFESTO.json).
- [Dependências de runtime e build](docs/DEPENDENCIAS_RUNTIME_BUILD.md), [inventário de componentes nativos](docs/INVENTARIO_COMPONENTES_NATIVOS.md) e [matriz de redistribuição](docs/MATRIZ_REDISTRIBUICAO.md).
- Os SBOMs históricos em [docs/inventarios](docs/inventarios/) distinguem ferramentas de build, núcleo distribuído e componentes opcionais. Não certificam artefatos posteriores.

## Núcleo do DBRE

- CPython, Flutter, Dart, plugins e recursos gráficos: preserve os avisos e licenças originais das versões efetivamente incorporadas.
- SQLCipher Community utiliza tecnologia da Zetetic LLC. Consulte a licença original do motor, a licença do wrapper sqlcipher3 e os avisos do provedor criptográfico. O aplicativo inclui a atribuição e o texto local.
- Certifi: MPL-2.0. Preserve os avisos e disponibilize a forma fonte correspondente conforme a licença. Para a versão 2026.11.20 auditada, consulte os [arquivos oficiais da distribuição](https://pypi.org/project/certifi/2026.11.20/#files). Confirme a versão e o hash em cada release.
- Os componentes Python e nativos restantes mantêm suas licenças e atribuições próprias, conforme o inventário e o acervo.

## Drivers opcionais

Os drivers Microsoft, IBM, Oracle, Firebird e demais conectores Python são obtidos pelo usuário de seus fornecedores, com revisão de termos e armazenamento no perfil local. Não integram o payload principal auditado do DBRE 1.3.0. O uso de componentes externos não implica autorização de redistribuição de seus arquivos. A guia Ajuda > Licenças de terceiros mostra os documentos locais disponíveis, inclusive dos componentes instalados sob demanda.

## Instalador Windows

Os runtimes Visual C++ e as ações WiX incorporadas exigem verificação separada de permissões, avisos e fontes correspondentes. Os termos de uso da ferramenta WiX, incluindo OSMF quando aplicável, também devem ser avaliados. A autorização do código original do DBRE não encerra essas obrigações.

Este documento é um índice de atribuições, não uma autorização de redistribuição. Consulte a [auditoria de licenciamento](docs/RELATORIO_LICENCIAMENTO.md) e a [decisão por artefato](docs/inventarios/redistribuicao-1.3.0.json) antes de publicar binários. A composição e os avisos finais devem corresponder à release exata.
