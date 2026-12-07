# Proposta de metadados de licenciamento

**Alteração não aplicada.** O trecho abaixo se destina ao `pyproject.toml` após autorização expressa do titular e confirmação da autoria e do alcance da concessão. Preserve o nome do pacote, a versão, os pontos de entrada e os requisitos atuais.

```toml
[project]
authors = [{ name = "Leonardo Nicolas" }]
license = "Apache-2.0"
license-files = ["LICENSE", "NOTICE"]
```

Adicione as chaves à tabela existente. O `LICENSE` deverá conter o texto canônico escolhido, e o `NOTICE` deverá refletir as atribuições revisadas. Se um arquivo de aviso separado precisar acompanhar o wheel do próprio DBRE, inclua seu nome explicitamente em `license-files`. O wheel deve descrever o código distribuído por ele. O build Flet e o MSI precisam de inventários e avisos próprios, pois incluem dependências e binários além desse wheel.

Padrões aplicáveis. [PEP 639](https://peps.python.org/pep-0639/) · [Apache Software Foundation](https://www.apache.org/legal/apply-license.html)
