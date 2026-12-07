# Auditoria de publicação

## Inventário

O levantamento partiu da raiz e incluiu arquivos ocultos, código, testes, documentação, recursos, arquivos compactados, binários, instaladores, ambientes de desenvolvimento e diretórios de evidências. As dependências foram tratadas como componentes de terceiros. O Git estava vazio no inventário inicial. Na reinspeção local havia 26 entradas no índice, um commit alcançável, um commit solto e nenhum remote. Foi verificado o conteúdo dos 27 blobs, os caminhos das duas árvores e as mensagens dos dois commits. O scanner retornou zero ocorrências. A auditoria manteve os metadados pessoais do Git fora dos relatórios.

As verificações identificaram 16 contêineres ZIP no material separado. O acervo incluía ocorrências de identidade anterior, nomes privados, exportações de inventário e registros de infraestrutura. Seus arquivos originais estão preservados em diretório local irmão, fora da raiz que poderá ser publicada.

## Barreiras de publicação

1. **Código versionável.** `scripts/auditar_publicacao.py` consulta arquivos rastreados e candidatos não ignorados. Um item rastreado continua sujeito a auditoria mesmo se entrar no `.gitignore`. Se o arquivo de trabalho mudou após o preparo do índice, o scanner verifica também o blob que entraria no commit. Em uma cópia sem Git, a auditoria percorre a árvore e descarta somente as áreas locais conhecidas.
2. **Staging do aplicativo.** O manifesto contém módulos Python, ícones, arquivos de configuração e consultas SQL selecionados. Testes, scripts, documentos privados, evidências, exportações, bancos e instaladores nunca são copiados implicitamente para essa entrada.
3. **Payload.** Build Flet e coleta WiX auditam o diretório distribuível na íntegra, inclusive arquivos ignorados pelo Git. São verificadas as extensões privadas, o layout, identificadores, caminhos e metadados do aplicativo. A primeira compilação detectou caminhos locais em bytecode e um log de diagnóstico do driver. A linha de build passou a preservar fontes Python e a purgar somente aquele log gerado na saída.
4. **Compactação.** ZIP, wheel, documentos baseados em ZIP e TAR suportados são examinados sem extração arbitrária. A auditoria impõe limites de entrada, tamanho expandido agregado, contagem e profundidade. Bloqueia caminhos ambíguos, assinaturas de arquivos compactados disfarçados por outra extensão e formatos opacos. No payload Windows, também lê o aviso legal compactado do Flutter. O build WiX descompacta seu próprio CAB e compara cada arquivo por SHA-256 com a distribuição Flet auditada e as notas de versão selecionadas.
5. **Allowlist técnica.** Ícones Flet, nomes de APIs, um alias SQL, certificados públicos fornecidos por bibliotecas e abreviações de compatibilidade são avaliados no respectivo contexto. A auditoria verifica o TAR de fusos horários da biblioteca externa e permite aliases estruturais de bundles somente quando os destinos pertencem à própria distribuição. As próprias expressões do auditor ficam fora do produto compilado.
6. **Saída do MSI.** O pipeline disponibiliza somente o pacote validado e seu SHA-256 na pasta distribuível. As fontes geradas e os símbolos de depuração contêm caminhos da máquina de build e permanecem junto aos logs locais.

O scanner reporta localização e categoria. Ele verifica formatos de tokens, chaves, credenciais em URLs e campos conhecidos de credenciais em arquivos de configuração. Os valores encontrados ficam fora da saída. A inspeção de imagens e binários inclui metadados e a revisão da origem dos recursos próprios. A auditoria não faz descompilação completa de DLLs nem reconhecimento de texto dentro de imagens.

## Comandos

```powershell
& .\.venv\Scripts\python.exe -B -I scripts/auditar_publicacao.py
& .\.venv\Scripts\python.exe -B -I scripts/auditar_publicacao.py --mode payload --root '<pasta-do-build>'
git status --short --branch
git ls-files
git rev-list --all --count
git count-objects -v
```

## Estratégia para a futura publicação

Prepare uma cópia independente apenas com os arquivos analisados. Confira a lista que entrará no primeiro commit, repita a auditoria nessa cópia e preserve os avisos legais das dependências. Escolha a licença com o titular dos direitos antes de preparar a distribuição pública. Qualquer criação de repositório remoto ou publicação exige autorização posterior.
