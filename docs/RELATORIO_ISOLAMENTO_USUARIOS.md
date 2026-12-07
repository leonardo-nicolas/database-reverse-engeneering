# Homologação de isolamento entre usuários

O caminho de componentes parte da pasta de dados da conta atual e acrescenta sistema, arquitetura e ABI. O gerenciador valida a conta, a ACL e os caminhos em cada operação que modifica o perfil. Grupos carregados permanecem protegidos por travas no sistema operacional até o processo encerrar.

O runner do Windows Sandbox prepara duas contas padrão. A primeira obtém Psycopg2 e Paramiko. A segunda obtém oracledb e ibm_db. O kit offline guarda os wheels oficiais conferidos e o CPython embeddable para a prova de ABI sem instalação global de Python. O runner testa importação no mesmo processo, leitura e escrita negadas de manifestos de outra conta, leitura negada do cofre da outra conta, upgrade global e remoção de um componente sem afetação da outra conta.

No primeiro candidato, a conta A comprovou instalação e importação. A conta B abriu oracledb, mas a pesquisa de DLL do Python auxiliar omitia os CRTs ao lado do executável do DBRE. O roteiro passou a incluir explicitamente esse diretório do aplicativo na pesquisa de DLL do auxiliar. Esse ajuste pertence à infraestrutura de testes.

Na rodada com o MSI regenerado, as duas contas padrão completaram a primeira carga com o CPython embeddable e o `site-packages` do produto instalado. Cada conta encontrou somente os próprios grupos e manteve sua credencial sintética. O Windows negou leitura e escrita do manifesto alheio, leitura de seu cofre e acesso à sua chave mestra. [JSON consolidado](inventarios/homologacao-dbre-1.3.0.json)

Depois do upgrade global, a conta A removeu Psycopg2 e manteve Paramiko. A conta B manteve oracledb e ibm_db. As duas repetiram a importação e a verificação de credencial e ACL. A sessão foi encerrada por solicitação do responsável antes do ensaio com duas instalações individuais em contas distintas.
