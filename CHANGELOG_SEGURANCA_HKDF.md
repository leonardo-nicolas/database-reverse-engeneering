# Atualização de segurança e autocomplete

- Derivação HKDF-SHA256 de quatro chaves separadas: SQLCipher, credenciais de banco, saltos SSH e proxy.
- Migração de configurações anteriores usando SQLCipher `PRAGMA rekey`, com backup criptografado automático `config.db.pre-hkdf-*`.
- Atualização dos tokens Fernet legados em transação (marcador `info.version`), com recuperação de falha.
- Históricos separados de perfis de banco, SSH e proxy; senhas mascaradas, criptografadas e nunca incluídas em sugestões.
- Autocomplete individual por salto SSH e proxy, com seleção explícita de perfis salvos, inclusive passphrase e chave privada.
- Salva credenciais após conexão final bem-sucedida ou testes SSH/proxy bem-sucedidos (com opção Lembrar).
- Sugestões persistentes, por categoria, de caminhos Firebird, Oracle Instant Client, SSH private key e driver ODBC legado.
- Apagar histórico limpa perfis, senhas de SSH/proxy e sugestões de caminhos.
- 85 testes aprovados; testes reais de SQLCipher, keyring nativo, interface Flet e SSH/Proxy externo ainda pendentes.

**Antes de atualizar:** guarde uma cópia offline do diretório de configurações. Confira as credenciais depois da migração e só então descarte a cópia cifrada pré-HKDF. Chave mestra perdida não é recuperável por backup.
