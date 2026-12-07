# Proposta de informações legais no Flet

**Alteração não aplicada.**

Acrescente **Sobre e licenças** às Configurações ao lado das guias existentes. Use a versão do aplicativo obtida pelo mesmo resolvedor da splash. Mostre a licença do código original somente depois de autorizada e aplicada. Identifique o perfil do binário e apresente os avisos de terceiros separadamente.

Organize a tela em **Aplicativo**, **Componentes de terceiros** e **Código-fonte correspondente**. Cada componente deve abrir o texto integral local e mostrar versão, licença e origem. Inclua a atribuição do SQLCipher Community com acesso ao texto e às licenças criptográficas. Ofereça acesso aos avisos do Flutter e às fontes de bibliotecas LGPL, MPL e WiX incorporadas. Os avisos locais devem estar legíveis sem rede.

Gere um índice por artefato a partir do SBOM e dos avisos aprovados. Quando houver autorização para mudar o build, inclua no manifesto de staging somente o índice e os textos aplicáveis à release. Verifique que todo item do índice resolve para um arquivo local e que o CAB entrega o mesmo material. Não use esta guia como aceite contratual. O aceite de termos proprietários que o exigem deve ocorrer no fluxo licenciado de redistribuição, com evidência separada.
