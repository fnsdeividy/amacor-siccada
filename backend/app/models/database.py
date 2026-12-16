from app import db
from flask import current_app
import os
from datetime import timedelta, datetime


def normalizar_email(email):
    """E-mail como é comparado no login: sem espaços nas pontas e minúsculo."""
    return (email or '').strip().lower()

# compara o e-mail gravado sem diferença de maiúsculas/espaços (o banco tem
# e-mails cadastrados com maiúscula e espaço sobrando)
EMAIL_IGUAL = "lower(trim(email)) = ?"


def get_db_connection(database_path=None):
    """
    Retorna uma conexão com o banco de dados.
    Se `database_path` for fornecido, usa esse caminho; caso contrário, usa o banco configurado no Flask.
    """
    db_path = database_path or current_app.config['DATABASE']
    print(f"Conectando ao banco: {db_path}")  # Adicione este print
    print("Banco usado:", os.path.abspath(current_app.config['DATABASE']))
    conn = db.connect(db_path)
    conn.row_factory = db.Row
    return conn

def query_db_doc(query, one=False, database_path=None):
    """
    Executa uma consulta no banco de dados.
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute(query)
    rv = cur.fetchall()
    conn.close()
    return (rv[0] if rv else None) if one else rv


def query_db(query, args=(), one=False, database_path=None):
    """
    Executa uma consulta no banco de dados.
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute(query, args)
    rv = cur.fetchall()
    conn.close()
    return (rv[0] if rv else None) if one else rv

def alter_db(query, args=(), database_path=None):
    """
    Executa uma alteração no banco de dados (INSERT, UPDATE, DELETE).
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    try:
        cur.execute(query, args)
        conn.commit()
    except db.Error as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def update_db(query, args=(), database_path=None):
    """
    Executa uma atualização no banco de dados.
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    try:
        cur.execute(query, args)
        conn.commit()
    except db.Error as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def mudar_senha(email, novasenha, database_path=None):
    from ..verifix import verificar_injection
    if verificar_injection([email, novasenha]):
        return False

    conn = get_db_connection(database_path)
    cur = conn.cursor()

    usuario = query_db(
            f"SELECT * FROM usuarios WHERE {EMAIL_IGUAL}",
            (normalizar_email(email),),
            one=True
        )

    if usuario:
           conn = db.connect(current_app.config['DATABASE'])
           cur = conn.cursor()
           cur.execute(
               "UPDATE USUARIOS SET senha = ? WHERE id = ?",
               (novasenha, usuario['id']),
           )
           
    conn.commit()
    conn.close()
    return True

def _idade_dependente(idade, data_nascimento):
    """Idade como número, ou calculada pela data de nascimento; None se não der."""
    texto = str(idade).strip() if idade is not None else ''
    if texto:
        try:
            return float(texto.replace(',', '.'))
        except ValueError:
            pass
    for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            nasc = datetime.strptime(str(data_nascimento).strip(), fmt).date()
        except (TypeError, ValueError):
            continue
        hoje = datetime.now().date()
        return hoje.year - nasc.year - ((hoje.month, hoje.day) < (nasc.month, nasc.day))
    return None


def motivo_erro_venda(erro):
    """Traduz o erro de salvar_venda numa mensagem para o usuário (SQLite e Postgres)."""
    texto = str(erro)
    baixo = texto.lower()
    if isinstance(erro, ValueError) and texto.startswith('Data invalida'):
        return texto
    if 'numero_proposta' in baixo and ('unique' in baixo or 'duplicate' in baixo):
        return "Proposta já cadastrada. Verifique o número da proposta."
    if 'titulares' in baixo and ('unique' in baixo or 'duplicate' in baixo):
        return "Dados de titular já cadastrado, verifique as informações da venda"
    if 'responsavel' in baixo and ('unique' in baixo or 'duplicate' in baixo):
        return "Dados de responsavel já cadastrado, verifique as informações da venda"
    if 'not null' in baixo or 'not-null' in baixo:
        coluna = getattr(getattr(erro, 'diag', None), 'column_name', None)
        sufixo = f" (campo: {coluna})" if coluna else ""
        return f"Algum campo obrigatório não foi preenchido{sufixo}."
    if 'foreign key' in baixo:
        return "Dados relacionados não encontrados. Verifique dependentes/titular."
    if 'invalid input syntax' in baixo:
        return f"Algum campo numérico foi preenchido com valor inválido ({texto.splitlines()[0]})."
    return f"Erro inesperado ao salvar a venda ({type(erro).__name__}: {texto.splitlines()[0][:200] if texto else ''})."


def numero_proposta_inclusao(numero_contrato, database_path=None):
    """Número de proposta livre para uma inclusão no contrato.

    A inclusão usa o número do contrato como proposta, mas `numero_proposta`
    é único: a partir da segunda inclusão no mesmo contrato vira
    CONTRATO-2, CONTRATO-3...
    """
    base = (numero_contrato or '').strip()
    conn = get_db_connection(database_path)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT numero_proposta FROM venda WHERE numero_proposta = ? OR numero_proposta LIKE ?",
            (base, base + '-%'),
        )
        # no Postgres o LIKE vira ILIKE: compara sem diferenciar maiúsculas
        usados = {(linha[0] or '').strip().lower() for linha in cur.fetchall()}
    finally:
        conn.close()
    if base.lower() not in usados:
        return base
    maior = 1
    for numero in usados:
        sufixo = numero[len(base) + 1:]
        if numero.startswith(base.lower() + '-') and sufixo.isdigit():
            maior = max(maior, int(sufixo))
    return f"{base}-{maior + 1}"


_cpf_titular_repetivel_ok = False


def garantir_cpf_titular_repetivel(conn):
    """Tira a unicidade de titulares.cpf (uma vez por processo).

    O banco veio do SQLite com `cpf TEXT NOT NULL UNIQUE`, mas a mesma pessoa
    pode ser titular em mais de uma proposta: cada inclusão grava o incluído
    como titular de uma proposta nova (CONTRATO-2...), e quem cancela e volta
    também. Com o índice único, essas inclusões davam "Dados de titular já
    cadastrado". Fica um índice comum no lugar, para as buscas por CPF.
    """
    global _cpf_titular_repetivel_ok
    if _cpf_titular_repetivel_ok:
        return
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT con.conname AS restricao, NULL AS indice
              FROM pg_constraint con
              JOIN pg_class tab ON tab.oid = con.conrelid
             WHERE tab.relname = 'titulares' AND con.contype = 'u'
               AND con.conkey = ARRAY[(SELECT attnum FROM pg_attribute
                                        WHERE attrelid = tab.oid AND attname = 'cpf')]::int2[]
            UNION ALL
            SELECT NULL, idx.relname
              FROM pg_index i
              JOIN pg_class idx ON idx.oid = i.indexrelid
              JOIN pg_class tab ON tab.oid = i.indrelid
             WHERE tab.relname = 'titulares' AND i.indisunique AND NOT i.indisprimary
               AND i.indnatts = 1
               AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.indexrelid)
               AND (SELECT attname FROM pg_attribute
                     WHERE attrelid = tab.oid AND attnum = i.indkey[0]) = 'cpf'
        """)
        alvos = cur.fetchall()
        for restricao, indice in alvos:
            if restricao:
                cur.execute(f'ALTER TABLE titulares DROP CONSTRAINT "{restricao}"')
            else:
                cur.execute(f'DROP INDEX IF EXISTS "{indice}"')
            print(f"[titulares] unicidade de cpf removida: {restricao or indice}")
        cur.execute("CREATE INDEX IF NOT EXISTS titulares_cpf_idx ON titulares (cpf)")
        conn.commit()
    except db.Error:
        # outro processo pode ter feito o mesmo ao mesmo tempo; tenta de novo
        # na próxima venda
        conn.rollback()
        return
    _cpf_titular_repetivel_ok = True


def salvar_venda(venda, responsavel, titular, dependentes, database_path=None):
    from ..api_conex.conections import email_gmail, msg_email
    from ..verifix import validar_data_introduzida
    """
    Salva os dados da venda, responsável, titular e dependentes no banco de dados.
    Agora usa apenas proposta_id (TEXT) como referência, sem venda_id.
    """
    conn = None
    try:
        def _validar_data_campo(valor_data, nome_campo, ano_minimo=1900, permitir_hoje=True):
            resultado = validar_data_introduzida(
                valor_data,
                ano_minimo=ano_minimo,
                permitir_hoje=permitir_hoje,
            )
            if not resultado.get('valida'):
                raise ValueError(f"Data invalida em {nome_campo}: {resultado.get('mensagem')}")

        # Validacoes de data antes de qualquer INSERT
        _validar_data_campo(venda.get('data_venda'), 'data_venda', ano_minimo=2000, permitir_hoje=True)
        _validar_data_campo(responsavel.get('data_nascimento'), 'responsavel.data_nascimento', ano_minimo=1900, permitir_hoje=True)
        _validar_data_campo(titular.get('data_nascimento'), 'titular.data_nascimento', ano_minimo=1900, permitir_hoje=True)

        if dependentes:
            for i, dependente in enumerate(dependentes, start=1):
                _validar_data_campo(
                    dependente.get('data_nascimento'),
                    f'dependente[{i}].data_nascimento',
                    ano_minimo=1900,
                    permitir_hoje=True,
                )

        # Idade do dependente vai para uma coluna numérica no Postgres: vazio
        # quebra o INSERT. Se o navegador não calculou, calcula aqui pela data.
        if dependentes:
            for dependente in dependentes:
                dependente['idade_dependente'] = _idade_dependente(
                    dependente.get('idade_dependente'), dependente.get('data_nascimento')
                )

        conn = get_db_connection(database_path)
        garantir_cpf_titular_repetivel(conn)
        cur = conn.cursor()

        print('tentando salvar venda')

        # Inserir dados da venda
        cur.execute("""
            INSERT INTO venda (numero_proposta, data_venda, tipo_contrato, tipo_produto, corretor_resp, status, digitador, valor_venda, dt_cadastro, taxa_inscricao, iss, valor_tabela, vidas, nome_responsavel,tipo_pagamento)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (venda['numero_proposta'], venda['data_venda'], venda['tipo_contrato'], venda['tipo_produto'],
              venda['corretor_resp'], venda['status'], venda['digitador'], venda['valor_venda'], venda['dt_cadastro'], 
              venda['taxa_inscricao'], venda['iss'], venda['valor_tabela'], venda['vida'], venda['nome_responsavel'],venda['tipo_pagamento']))
        print(venda['tipo_pagamento'])

        proposta_id = venda['numero_proposta']  # Usar o número da proposta como referência
        print("numero_proposta",venda['numero_proposta'])
        print(proposta_id)
        # Inserir dados do responsável
        cur.execute("""
            INSERT INTO responsavel (proposta_id, nome, cpf, data_nascimento, cep, celular, email, estado_civil, complemento_cep, rg,socio,cnpj)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,?,?,?)
        """, (proposta_id, responsavel['nome'], responsavel['cpf'], responsavel['data_nascimento'],
              responsavel['cep'], responsavel['celular'], responsavel['email'], responsavel['estado_civil'], responsavel['endereco'], responsavel['rg'],responsavel['nome_socio'],responsavel['cnpj']))
        print('dados de responsavel inseridos')
        # Inserir dados do titular
        cur.execute("""
            INSERT INTO titulares (proposta_id, nome, cpf, data_nascimento, idade,grau_parentesco, cep, celular, email, estado_civil, nome_mae, nome_pai, sexo, numero_rg, valor_titular)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (proposta_id, titular['nome'], titular['cpf'], titular['data_nascimento'], titular['idade'],titular['grau_parentesco'],
              titular['endereco'], titular['celular'], titular['email'], titular['estado_civil'],
              titular['nome_mae'], titular['nome_pai'], titular['sexo'], titular['rg'],titular['valor_titular']))

        # Inserir dados dos dependentes
        if dependentes:
            for dependente in dependentes:
                print("dependentes",dependentes)
                
                cur.execute("""
                    INSERT INTO dependentes (proposta_id, nome, cpf, data_nascimento, grau_parentesco, cpf_titular,nome_mae,sexo, valor_dependente, idade_dependente)
                    VALUES (?, ?, ?, ?, ?, ?,?,?,?,?)
                """, (proposta_id, dependente['nome'], dependente['cpf'], dependente['data_nascimento'],
                    dependente['grau_parentesco'], dependente['cpf_titular'],dependente['mae_dependente'],dependente['dependente_sexo'], dependente['valor_dependente'], dependente['idade_dependente']))

        conn.commit()
        conn.close()

    except Exception as e:
        print("erro em:", e)
        # a validação de datas falha antes de abrir a conexão
        if conn is not None:
            conn.rollback()
            conn.close()
        raise
    
def get_email(proposta_id, database_path=None):
    print(f"Proposta ID para email recebido: {proposta_id}")
    conn = get_db_connection(database_path)
    cur=conn.cursor()

    cur.execute("SELECT email FROM responsavel WHERE proposta_id = ?", (proposta_id,))
    email= cur.fetchone()
    conn.close()
    print('email enviado', email)
    return email['email'] if email else None

def get_nome(proposta_id, database_path=None):
    print(f"proposta recebida: {proposta_id}") 
    conn = get_db_connection(database_path)
    cur=conn.cursor()

    cur.execute("SELECT nome FROM responsavel WHERE proposta_id = ?", (proposta_id,))
    nome= cur.fetchone()
    conn.close()
    print('nome enviado: ', nome['nome'])
    return nome['nome'] if nome else None

def listar_vendedor(database_path= None):
    conn = get_db_connection(database_path)
    cur=conn.cursor()
    cur.execute("SELECT * FROM usuarios WHERE classe_usuario = 'vendedor'")
    vendedores = cur.fetchall()
    cur.close()
    conn.close()
    return vendedores

def get_acompanhar_cnt(tipo_consulta, valor_espex, database_path= None):
    conn = get_db_connection(database_path)
    cur=conn.cursor()

    print (f'consultando para {tipo_consulta} com valor {valor_espex}')

    if tipo_consulta == 'corretor':
        cur.execute("SELECT * FROM venda WHERE corretor_resp = ? ORDER BY data_venda DESC", (valor_espex,))
        result = cur.fetchall()
        
    elif tipo_consulta == 'filtar':
        cur.execute("SELECT * FROM venda WHERE status= ? ORDER BY data_venda DESC", (valor_espex,))
        result = cur.fetchall()
    

    return result
    
def get_info_clinica(id_clinica, database_path=None):
    conn = get_db_connection(database_path)
    cur=conn.cursor()

    cur.execute("""
        SELECT
    """)


    

def get_status(proposta_id, database_path=None):
    print(f"proposta recebida: {proposta_id}") 
    conn = get_db_connection(database_path)
    cur=conn.cursor()

    cur.execute("SELECT status FROM venda WHERE numero_proposta = ?", (proposta_id,))
    status= cur.fetchone()
    conn.close()
    print('status: ', status)
    return status['status'] if status else None

def atualizar_status_documentos_proposta(proposta_id, nota_inclusa=False, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    try:
        cur.execute(
            "UPDATE venda SET documento_enviado = 1 WHERE numero_proposta = ?",
            (proposta_id,)
        )

        if nota_inclusa:
            cur.execute(
                "UPDATE venda SET nota_inclusa = 1 WHERE numero_proposta = ?",
                (proposta_id,)
            )
            cur.execute(
                "UPDATE venda SET status = 'nota emitida' WHERE numero_proposta = ?",
                (proposta_id,)
            )

        conn.commit()
    except db.Error as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def senha_aleatoria(tamanho,email):
    import random
    import string
    from ..cripto import hash_senha
    # Define os caracteres permitidos na senha
    caracteres = string.ascii_letters + string.digits

    # Gera uma senha aleatória de 12 caracteres
    senha = ''.join(random.choice(caracteres) for _ in range(tamanho))
    #alterar senha no usuario
    
    print(f"Senha gerada: {senha}")

    senhahash= hash_senha(senha)
    print(f"Senha hasheada: {senhahash}")

    database_path = None
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute(f"""
        UPDATE usuarios SET senha = ? WHERE {EMAIL_IGUAL}""", (senhahash, normalizar_email(email)))
    conn.commit()
    conn.close()

    return senha

def get_pagamento(data_pagamento, valor, numero_contrato,database_path=None):
    print(f"dados recebidos: {data_pagamento, valor}") 
    conn = get_db_connection(database_path)
    cur=conn.cursor()

    cur.execute("""
    SELECT id FROM pagamentos 
    WHERE valor = ? AND data_pagamento = ? AND ncontrato = ?
    ORDER BY id DESC 
    LIMIT 1
    """, (valor, data_pagamento,numero_contrato))
    id= cur.fetchone()
    conn.close()
    print(f'id retornado: ,{ id}')
    return id['id'] if id else None


def get_from_sig(numero_contrato, database_path=None):
    """Busca informações na tabela beneficiarios e mapeia os dados do SIG para o formato esperado"""
    
    # Mapeamento das colunas do SIG para as colunas da tabela 'beneficiarios'
    sig_to_beneficiarios_map = {
        'sCpfCgcResp': 'cpf',
        'sNomeResp': 'nome_responsavel',
        'sNumeroCNT': 'numero_contrato',
        'dNascimentoTIT': 'data_nascimento',
        'Fone_CNT': 'celular',
        'sCodigoUSR': 'codigo_usr',
        'sNomeTIT': 'nome_titular',
        'dMatricula': 'data_venda',
        'dExclusao': 'data_exclusao',
        'sMotivoCancelamentoTIT': 'motivo_cancelamento',
        'sDescricaoCancTit': 'descricao_cancelamento',
        'sCpfUSR': 'cpf_usr',
        'sNomeUSR': 'nome_usr',
        'dNascimento': 'data_nascimento_usr',
        'sTipoUsuario': 'tipo_usuario',
        'sNomePRD': 'tipo_produto',
        'cPrecoPRD': 'preco_produto',
        'IdadeUSR': 'idade_usr',
        'IdadeTIT': 'idade_titular',
        'TempoPermanenciaUSR': 'tempo_permanencia_usr',
        'TempoPermanenciaTIT': 'tempo_permanencia_titular',
    }
    
    try:
        # Conectando ao banco de dados
        conn = get_db_connection(database_path)
        cur = conn.cursor()

        # Executando a query para pegar os dados do SIG
        cur.execute("""
            SELECT * FROM beneficiarios 
            WHERE sNumeroCNT = ? 
        """, (numero_contrato,))
        
        # Obtendo o resultado
        resultado = cur.fetchone()
        
        if resultado:
            # Convertendo para dict e aplicando o mapeamento das chaves
            dados_sig = dict(resultado)
            
            
            # Mapeando os dados para o formato esperado pela tabela 'beneficiarios'
            dados_mapeados = {sig_to_beneficiarios_map.get(key, key): value for key, value in dados_sig.items()}
            
            # Retorna os dados já no formato mapeado
            dados_mapeados['info_origem'] = 'sig'
            return dados_mapeados
        else:
            return None
            
    except Exception as e:
        print(f'Erro ao buscar no SIG: {e}')
        return None
    finally:
        if 'conn' in locals():
            conn.close()


def get_from_siccada(numero_contrato, database_path=None):
    """Busca informações nas tabelas venda + responsavel"""
    try:
        conn = get_db_connection(database_path)
        conn.row_factory = db.Row  # faz cada linha agir como um dict
        cur = conn.cursor()

        # Busca proposta
        cur.execute("""
            SELECT numero_proposta FROM venda 
            WHERE numero_contrato = ?
        """, (numero_contrato,))
                    
        resultado = cur.fetchone()
        dados_siccada= dict(resultado)
        dados_siccada['info_origem'] = 'siccada'
        return dict(resultado) if resultado else None
        
    except Exception as e:
        print(f'Erro ao buscar no SICCADA: {e}')
        return None
    finally:
        if 'conn' in locals():
            conn.close()


def get_info_cnt(numero_contrato, database_path=None):
    print(f"Buscando informações para contrato: {numero_contrato}")
    
    print("buscando de SIG")

    dados=get_from_sig(numero_contrato)
    if dados==None:
        print("não encontrados em SIG")
        print("buscando em SICCADA")
        dados= get_from_siccada(numero_contrato)
        print (dados)

    elif dados != None: 
        print("dados recebidos a partir do SIG")
        
        print(dados)



    return dados
    
def get_contrato(cpf, database_path=None):
    print(f"dados recebidos: {cpf}") 
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT sNumeroCNT FROM beneficiarios 
        WHERE sCpfCgcResp = ? 
    """, (cpf,))  

    resultado = cur.fetchone()
    conn.close()

    print(f'id retornado: {resultado}')
    return resultado['sNumeroCNT'] if resultado else None

def get_nome_contrato(cpf,database_path=None):
    print(f"dados recebidos: {cpf}") 
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT sNomeResp FROM beneficiarios 
        WHERE sCpfCgcResp = ? 
    """, (cpf,))  

    resultado = cur.fetchone()
    conn.close()

    print(f'responsavel retornado: {resultado}')
    return resultado['sNomeResp'] if resultado else None

def get_carteirinha(cpf, database_path=None):
    print(f"dados recebidos: {cpf}") 
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT sCodigoUSR FROM beneficiarios 
        WHERE sCpfUSR = ? 
    """, (cpf,))  

    resultado = cur.fetchone()
    conn.close()

    print(f'responsavel retornado: {resultado}')
    return resultado['sNomeResp'] if resultado else None

def get_carteirinha_to_app(cpf, database_path=None):
    from ..verifix import verificar_injection
    if verificar_injection(cpf):
        return None

    print(f"dados recebidos: {cpf}") 
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT * FROM beneficiarios 
        WHERE sCpfUSR = ? AND 
        dExclusaoUSR IS NULL
        
    """, (cpf,))  

    resultado = cur.fetchone()
    conn.close()

    print(f'responsavel retornado: {resultado}')
    
    # Converte o resultado em um dicionário
    if resultado:
        result= (dict(resultado))
        print (result)
        return result
    
    return None

def get_payment_to_app(data, database_path=None):
    from ..verifix import verificar_injection
    if verificar_injection(data):
        return None

    print(f"dados recebidos: {data}")
    ncontrato= data
    print(f"dados recebidos: {ncontrato}") 
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
       SELECT * FROM boletos
                WHERE contrato = ?
        
    """, (ncontrato,))  
    resultado = cur.fetchall()
    conn.close()

    print(f'responsavel retornado: {resultado}')
    
    # Converte o resultado em um dicionário
    for result in resultado:
        print(dict(result))
    if resultado:
        return [dict(row) for row in resultado]
    return None

def get_especialidade_to_app(especialidade, database_path= None):
    from ..verifix import verificar_injection
    if verificar_injection(especialidade):
        return None

    print('dados recebidos:', especialidade)
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT c.* 
        FROM clinicas c
        INNER JOIN clinica_especialidade ce ON c.id = ce.clinica_id
        INNER JOIN especialidades e ON ce.especialidade_id = e.id
        WHERE LOWER(e.nome) LIKE LOWER(?) AND status = 'credenciada';
    """,(especialidade,))

    resultado = cur.fetchall()
    conn.close()
    for result in resultado:
        print(dict(result))
    if resultado:
        return [dict(row) for row in resultado]
    return None

def get_data_status_plano_to_app(contrato, database_path=None):
    from ..verifix import verificar_injection
    if verificar_injection(contrato):
        return None

    print(f"dados recebidos: {contrato}")
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT status, complemento_fase FROM venda 
        WHERE numero_contrato = ? 
        AND (status = 'entrevista online enviada' OR status = 'kit enviado')
    """, (contrato,))
    
    resultado = cur.fetchone()
    conn.close()
    
    if resultado:
        # Converte a tupla para dicionário
        return {
            'status': resultado[0],
            'complemento_fase': resultado[1]
        }
    return None

def post_suspender_cnt_to_app(contrato, motivo, database_path=None):
    from ..verifix import verificar_injection
    if verificar_injection([contrato, motivo]):
        return False

    print(f"dados recebidos: {contrato}, motivo: {motivo}")
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    try:
        cur.execute("""
            UPDATE beneficiarios 
            SET motivo_suspensao = ?, suspenso = 1 
            WHERE sNumeroCNT = ?
        """, (motivo, contrato))

        # Verifica se alguma linha foi afetada
        if cur.rowcount > 0:
            print(f"✅ Contrato {contrato} suspenso com sucesso. Linhas afetadas: {cur.rowcount}")
        else:
            print(f"⚠️  Nenhum contrato encontrado com o número: {contrato}")

        conn.commit()
        
    except Exception as e:
        print(f"❌ Erro ao suspender contrato: {e}")
        conn.rollback()
        
    finally:
        conn.close()

    return True


def buscar_beneficiarios(termo, database_path=None):
    termo = (termo or '').strip()
    if not termo:
        return []

    like = f"%{termo}%"
    query = """
        SELECT * FROM beneficiarios
        WHERE sNumeroCNT LIKE ?
           OR sCodigoUSR LIKE ?
           OR sCpfUSR LIKE ?
           OR sCpfCgcResp LIKE ?
           OR sNomeUSR LIKE ?
           OR sNomeResp LIKE ?
        ORDER BY sNomeUSR
        LIMIT 200
    """
    resultado = query_db(query, (like, like, like, like, like, like), database_path=database_path)
    return [dict(row) for row in resultado] if resultado else []


def get_beneficiario(identificador, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT * FROM beneficiarios
        WHERE sCodigoUSR = ?
           OR sCpfUSR = ?
           OR sNumeroCNT = ?
        LIMIT 1
    """, (identificador, identificador, identificador))

    resultado = cur.fetchone()
    conn.close()
    return dict(resultado) if resultado else None


def update_beneficiario(codigo_usr, dados, database_path=None):
    campos_permitidos = {
        'sNomeUSR',
        'sCpfUSR',
        'sNomeResp',
        'sCpfCgcResp',
        'Fone_CNT',
        'sTipoUsuario',
        'dNascimento',
        'sNumeroCNT'
    }

    sets = []
    valores = []
    for campo, valor in (dados or {}).items():
        if campo in campos_permitidos and valor is not None:
            sets.append(f"{campo} = ?")
            valores.append(valor)

    if not sets:
        return False

    query = f"UPDATE beneficiarios SET {', '.join(sets)} WHERE sCodigoUSR = ?"
    valores.append(codigo_usr)
    update_db(query, valores, database_path=database_path)
    return True


def suspender_beneficiario(codigo_usr, motivo, database_path=None):
    update_db(
        "UPDATE beneficiarios SET motivo_suspensao = ?, suspenso = 1 WHERE sCodigoUSR = ?",
        (motivo, codigo_usr),
        database_path=database_path
    )


def reativar_beneficiario(codigo_usr, database_path=None):
    update_db(
        "UPDATE beneficiarios SET motivo_suspensao = NULL, suspenso = 0 WHERE sCodigoUSR = ?",
        (codigo_usr,),
        database_path=database_path
    )


def cancelar_beneficiario(codigo_usr, motivo, descricao, data_exclusao, database_path=None):
    update_db(
        """
        UPDATE beneficiarios
        SET dExclusaoUSR = ?,
            sMotivoCancelamentoTIT = ?,
            sDescricaoCancTit = ?,
            suspenso = 0
        WHERE sCodigoUSR = ?
        """,
        (data_exclusao, motivo, descricao, codigo_usr),
        database_path=database_path
    )


def get_data_relatorio(data_inicial, data_final, database_path=None):
    print(f"dados recebidos: data inicial:{data_inicial} data final: {data_final}")

    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT * FROM venda 
        WHERE data_venda BETWEEN ? AND ? 
    """, (data_inicial, data_final))

    # Obtendo todos os resultados como lista de dicionários
    col_names = [desc[0] for desc in cur.description]  # Pegando os nomes das colunas
    resultado = [dict(zip(col_names, row)) for row in cur.fetchall()]
    
    conn.close()

    print(f"Quantidade de resultados: {len(resultado)}")
    print(f"Primeiros 5 resultados: {resultado[:5]}")  # Mostrar os 5 primeiros resultados

    return resultado if resultado else None

def get_data_relatorio_wstatus(data_inicial, data_final, status, database_path=None):
    print(f"dados recebidos: data inicial:{data_inicial} data final: {data_final}")

    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT * FROM venda 
        WHERE data_venda BETWEEN ? AND ? AND status= ?
    """, (data_inicial, data_final, status))

    # Obtendo todos os resultados como lista de dicionários
    col_names = [desc[0] for desc in cur.description]  # Pegando os nomes das colunas
    resultado = [dict(zip(col_names, row)) for row in cur.fetchall()]
    
    conn.close()

    print(f"Quantidade de resultados: {len(resultado)}")
    print(f"Primeiros 5 resultados: {resultado[:5]}")  # Mostrar os 5 primeiros resultados

    return resultado if resultado else None

def get_boleto(contrato, database_path= None):
    print(f"dados recebidos: {contrato}")

    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT cod_barras FROM beneficiarios 
        WHERE sNumeroCNT = ?
    """, (contrato,))

    # Obtendo todos os resultados como lista de dicionários
    resultado = cur.fetchone()

    conn.close()

    cod_barras = resultado['cod_barras']  # Acessa o campo 'cod_barras' diretamente

    print(f"Valor do código de barras: {cod_barras}")

    return cod_barras
    
def get_senha(database_path=None):
    
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT senha FROM usuarios WHERE tipo_usuario IN ('vendas', 'administrativo') AND classe_usuario = 'supervisor'
    """, )
    resultado = cur.fetchall()
    conn.close()

    if resultado:
        return [row['senha'] for row in resultado]
    
def cancelar_proposta(proposta_id, last_resp,database_path=None):
    from ..utils import log_atualiza_status
    """
    Exclui uma proposta e todos os seus dados associados do banco de dados.
    """
    try:
        print("iniciando cancelamento proposta: ", proposta_id)

        conn = get_db_connection(database_path)
        conn.execute("PRAGMA foreign_keys = ON;")  # Ativa cascade
        cur = conn.cursor()

        cur.execute("UPDATE venda SET status = 'venda cancelada' WHERE numero_proposta = ?", (proposta_id,))

        
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()
        fase= 'venda cancelada'
        
        log_atualiza_status(proposta_id, fase, last_resp)

def excluir_proposta(proposta_id, motivo,database_path=None):
    from ..utils import log_exclusao_proposta
    """
    Exclui uma proposta e todos os seus dados associados do banco de dados.
    """
    conn = None
    try:
        dados= get_info_cancelamento(proposta_id)
        print(dados)
        print("iniciando exclusao proposta: ", proposta_id)

        conn = get_db_connection(database_path)
        cur = conn.cursor()

        # No Postgres as chaves estrangeiras não foram recriadas na migração,
        # então não há ON DELETE CASCADE: apaga os filhos explicitamente.
        # Sem isso o titular fica órfão e, como o CPF é UNIQUE, a próxima
        # proposta com o mesmo titular falha com "Dados de titular já cadastrado".
        for tabela in ('dependentes', 'titulares', 'responsavel'):
            cur.execute(f"DELETE FROM {tabela} WHERE proposta_id = ?", (proposta_id,))
        cur.execute("DELETE FROM venda WHERE numero_proposta = ?", (proposta_id,))
        conn.commit()
        valor_mensalidade= dados['valor_venda']
        vidas= dados['vidas']
        corretor_resp= dados['corretor_resp']

        log_exclusao_proposta(proposta_id, motivo, valor_mensalidade, vidas, corretor_resp)
    except Exception as e:
        if conn is not None:
            conn.rollback()
        raise e
    finally:
        if conn is not None:
            conn.close()

def get_dados_proposta(proposta_id, database_path=None):
    """
    Obtém os dados de uma proposta específica.
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT * FROM venda WHERE numero_proposta = ?
    """, (proposta_id,))
    
    venda = cur.fetchone()
    
    if not venda:
        conn.close()
        return None

    cur.execute("""
        SELECT * FROM responsavel WHERE proposta_id = ?
    """, (proposta_id,))
    
    responsavel = cur.fetchone()

    cur.execute("""
        SELECT * FROM titulares WHERE proposta_id = ?
    """, (proposta_id,))
    
    titular = cur.fetchone()

    cur.execute("""
        SELECT * FROM dependentes WHERE proposta_id = ?
    """, (proposta_id,))
    
    dependentes = cur.fetchall()

    conn.close()

    return {
        'venda': dict(venda),
        'responsavel': dict(responsavel) if responsavel else None,
        'titular': dict(titular) if titular else None,
        'dependentes': [dict(dep) for dep in dependentes]
    } if venda else None

def get_email_user(email, database_path=None):
    """
    Obtém o email de um usuário específico.
    """
    from ..verifix import verificar_injection
    if verificar_injection(email):
        return None

    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute(f"""
        SELECT email FROM usuarios WHERE {EMAIL_IGUAL}
    """, (normalizar_email(email),))
    
    resultado = cur.fetchone()
    
    conn.close()

    return resultado['email'] if resultado else None


def get_usuario_por_email_senha(email, senha, database_path=None):
    """Retorna o usuário autenticado por email e senha, ou None."""
    from ..verifix import verificar_injection
    if verificar_injection([email, senha]):
        return None

    conn = get_db_connection(database_path)
    garantir_coluna_ativo(conn)  # o login confere usuarios.ativo
    cur = conn.cursor()
    cur.execute(
        f"SELECT * FROM usuarios WHERE {EMAIL_IGUAL} AND senha = ? ORDER BY id",
        (normalizar_email(email), senha)
    )
    usuario = cur.fetchone()
    conn.close()
    return usuario


def usuario_existe_por_email(email, database_path=None):
    """Retorna True quando já existe usuário com o email informado."""
    from ..verifix import verificar_injection
    if verificar_injection(email):
        return False

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute(f"SELECT 1 FROM usuarios WHERE {EMAIL_IGUAL} LIMIT 1", (normalizar_email(email),))
    existe = cur.fetchone() is not None
    conn.close()
    return existe


def usuario_existe_por_cpf(cpf, database_path=None):
    """Retorna True quando já existe usuário com o CPF informado.

    Compara só os dígitos, porque há CPFs gravados com e sem máscara.
    """
    digitos = ''.join(ch for ch in str(cpf or '') if ch.isdigit())
    if not digitos:
        return False

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute("SELECT cpf FROM usuarios")
    existe = any(
        ''.join(ch for ch in str(row[0] or '') if ch.isdigit()) == digitos
        for row in cur.fetchall()
    )
    conn.close()
    return existe


def cadastrar_usuario(
    nome,
    cpf,
    email,
    senha,
    tipo_usuario,
    classe_usuario,
    identificador_proposta_pf=None,
    identificador_proposta_pj=None,
    database_path=None,
):
    """Cadastra um novo usuário na tabela usuarios."""
    from ..verifix import verificar_injection
    if verificar_injection([
        nome,
        cpf,
        email,
        senha,
        tipo_usuario,
        classe_usuario,
        identificador_proposta_pf,
        identificador_proposta_pj,
    ]):
        return False

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    try:
        # Compatibilidade com bancos já existentes.
        cur.execute("PRAGMA table_info(usuarios)")
        colunas = {row['name'] if hasattr(row, 'keys') else row[1] for row in cur.fetchall()}
        if 'identificador_proposta_pf' not in colunas:
            cur.execute("ALTER TABLE usuarios ADD COLUMN identificador_proposta_pf TEXT")
        if 'identificador_proposta_pj' not in colunas:
            cur.execute("ALTER TABLE usuarios ADD COLUMN identificador_proposta_pj TEXT")

        cur.execute(
            """
            INSERT INTO usuarios (
                nome,
                cpf,
                email,
                senha,
                tipo_usuario,
                classe_usuario,
                identificador_proposta_pf,
                identificador_proposta_pj
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nome,
                cpf,
                email,
                senha,
                tipo_usuario,
                classe_usuario,
                identificador_proposta_pf,
                identificador_proposta_pj,
            )
        )
        conn.commit()
        return True
    except db.IntegrityError:
        # CPF/email repetido (ou outra restrição do banco): avisa na tela
        # em vez de estourar erro 500.
        conn.rollback()
        return False
    except db.Error as e:
        conn.rollback()
        raise e
    finally:
        conn.close()


def corretora_existe_por_cnpj(cnpj, database_path=None):
    """Retorna True quando já existe corretora cadastrada com o CNPJ informado."""
    from ..verifix import verificar_injection
    if verificar_injection(cnpj):
        return False

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM corretora_ext WHERE cnpj = ? LIMIT 1", (cnpj,))
    existe = cur.fetchone() is not None
    conn.close()
    return existe

def get_propostas(database_path=None):

    try:
        # Estabelece a conexão com o banco de dados
        conn = get_db_connection(database_path)
        cur = conn.cursor()

        # Executa a consulta SQL
        cur.execute("""
        SELECT numero_proposta FROM venda WHERE exportado = 0 AND numero_contrato IS NULL
        """)

        # Obtém os nomes das colunas
        columns = [description[0] for description in cur.description]

        # Converte o resultado em uma lista de dicionários
        vendas = [dict(zip(columns, row)) for row in cur.fetchall()]
        
        conn.close()
        print("vendas:", vendas)
        return vendas

    
    except Exception as e:
        return str(e)
    
def get_export(numero_proposta, database_path=None):
    print("iniciando obtenção de dados do siccada para exportaçõa\n proposta recebida para exportação:", numero_proposta)

    try:
        # Estabelece a conexão com o banco de dados
        conn = get_db_connection(database_path)
        cur = conn.cursor()

        cur.execute("""
        SELECT * from venda WHERE numero_proposta = ?
        """,(numero_proposta,))
        colunas_venda = [desc[0] for desc in cur.description]
        dados_venda = [dict(zip(colunas_venda, row)) for row in cur.fetchall()]
        
        
        cur.execute("""
        SELECT * from titulares WHERE proposta_id = ?
        """,(numero_proposta,))
        colunas_titular = [desc[0] for desc in cur.description]
        dados_titular = [dict(zip(colunas_titular, row)) for row in cur.fetchall()]
        print(dados_titular)

        
        cur.execute("""
        SELECT * from dependentes WHERE proposta_id = ?
        """,(numero_proposta,))
        colunas_dependentes = [desc[0] for desc in cur.description]
        dados_dependentes = [dict(zip(colunas_dependentes, row)) for row in cur.fetchall()]
        
        conn.close()
        

        resultado= {
            "venda": dados_venda,
            "titulares": dados_titular,
            "dependentes": dados_dependentes
        }
        print("resultado",resultado)
                

        return resultado
    except Exception as e:
        return str(e)
        
def data_dashboard_adm(data_ref,database_path=None):
    from datetime import datetime, timedelta
    hoje = datetime.now().date()

    print(f"Data de hoje: {hoje}")

    ## Vendas dos dias no gap

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("""
        SELECT * FROM venda
                WHERE data_venda BETWEEN ? AND ?
    """, (data_ref, hoje))
    dados_venda= cur.fetchall()

    ##dados necessarios: #total de vendas, total por status, tempo medio entre entrada e saida, total por corretor:
    print(dados_venda)

    # Transformar os resultados em lista de dicionários
    vendas_formatadas = []
    for row in dados_venda:
        vendas_formatadas.append(dict(row))
    
    for row in cur.fetchall():
        dados_venda.append(dict(row))
    # Estatísticas por status
    cur.execute("""
        SELECT status, COUNT(*) as quantidade, 
               SUM(valor_venda) as valor_total, 
               AVG(valor_venda) as ticket_medio
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        GROUP BY status
        ORDER BY quantidade DESC
    """, (data_ref, hoje))
    
    stats_status = []
    for row in cur.fetchall():
        stats_status.append(dict(row))
    
    # Total geral de vendas
    total_vendas = sum(item['quantidade'] for item in stats_status)
    
    # Vendas por corretor
    cur.execute("""
        SELECT corretor_resp, COUNT(*) as quantidade, 
               SUM(valor_venda) as valor_total
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        GROUP BY corretor_resp
        ORDER BY quantidade DESC
    """, (data_ref, hoje))
    
    stats_corretor = []
    for row in cur.fetchall():
        stats_corretor.append(dict(row))
    
    # Evolução temporal (vendas por dia/semana/mês)
    cur.execute("""
        SELECT DATE(data_venda) as data, 
               COUNT(*) as quantidade,
               SUM(valor_venda) as valor_total
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        GROUP BY DATE(data_venda)
        ORDER BY data
    """, (data_ref, hoje))
    
    evolucao_temporal = []
    for row in cur.fetchall():
        evolucao_temporal.append(dict(row))
    
    conn.close()
    #tempo medio para o processo inteiro


    ## dados para pendentes do financeiro
    

    # Preparar dados para o dashboard
    dashboard_data = {
        'periodo': {
            'inicio': data_ref,
            'fim': hoje.strftime('%Y-%m-%d')
        },
        'resumo_geral': {
            'total_vendas': total_vendas,
            'valor_total': sum(item['valor_total'] or 0 for item in stats_status),
            'ticket_medio_geral': sum(item['valor_total'] or 0 for item in stats_status) / total_vendas if total_vendas > 0 else 0
        },
        'por_status': stats_status,
        'por_corretor': stats_corretor,
        'evolucao_temporal': evolucao_temporal,
        'vendas_detalhadas': vendas_formatadas[:20]  # Limitar para não sobrecarregar
    }
    
    return dashboard_data

def data_dashboard_cobranca(data_ref,database_path=None):
    from datetime import datetime, timedelta
    hoje = datetime.now().date()

    print(f"Data de hoje: {hoje}")
    ##dados necessarios: #total de pagamentos efetuados, total de pagamentos pendentes, total de pagamentos pagos em atraso, total pago antes do vencimento, cancelamento por inadimplencia
    
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    ##pendentes e atrasadas para baixa
    cur.execute("""
    SELECT COUNT(*) FROM pagamentos
        WHERE status = 'efetuado'
        AND data_cadastro < ?
        AND data_pagamento BETWEEN ? AND ?

    """,(hoje, data_ref, hoje))
    dados_pendente = cur.fetchone()[0]
    print(dados_pendente)

    #ultimos pgs
    
    cur.execute("""
    SELECT nresponsavel, valor, status, data_pagamento from pagamentos
    WHERE data_pagamento BETWEEN ? AND ?
    ORDER BY data_pagamento	DESC
            
    """,(data_ref, hoje))

    dados_pagamentos= []
    for row in cur.fetchall():
        dados_pagamentos.append(dict(row))
    
    ##pagos antes ou depois do vencimento
    cur.execute("""
        SELECT 
    COUNT(*) as quantidade,
    SUM(valor) as valor_total,
    'no prazo' as status_pagamento
FROM pagamentos
WHERE data_pagamento BETWEEN ? AND ? 
    AND data_pagamento <= data_vencimento
""",(data_ref, hoje))
    dados_em_dia=[]
    for row in cur.fetchall():
        dados_em_dia.append(dict(row))
    print(dados_em_dia)
    
    cur.execute("""
    SELECT 
        COUNT(*) as quantidade,
        SUM(valor) as valor_total,
        'atrasado' as status_pagamento
    FROM pagamentos
    WHERE data_pagamento BETWEEN ? AND ?
        AND data_pagamento > data_vencimento;
                    """,(data_ref, hoje))
    
    dados_atraso=[]
    for row in cur.fetchall():
        dados_atraso.append(dict(row))
    print(dados_atraso)

    ##evolução de vendas mes a mes
    cur.execute("""
        SELECT 
            strftime('%Y-%m', data_pagamento) as mes_ano, 
            count(*) as quantidade,
            sum(valor) as valor_total
        FROM pagamentos
        WHERE data_pagamento BETWEEN ? AND ?
        GROUP BY strftime('%Y-%m', data_pagamento)
        ORDER BY mes_ano;         
    """, (data_ref, hoje))
    
    mes_stats = []
    for row in cur.fetchall():
        mes_stats.append(dict(row))

    print (mes_stats)

    
    ##quantidade de cancelamentos por inadimplencia no periodo
    cur.execute("""
        SELECT COUNT(*) as quantidade_cancelamento
                FROM beneficiarios
                WHERE dExclusao BETWEEN ? AND ? 
                AND sMotivoCancelamentoTIT = '4.0'

    """, (data_ref, hoje))
    cancelamentos = cur.fetchone()


    total_faturado= sum(item['valor_total']or 0 for item in mes_stats)
    total_pagamentos= sum(item['quantidade']or 0 for item in mes_stats)
    dashboard_data = {
        'periodo': {
            'inicio': data_ref,
            'fim': hoje.strftime('%Y-%m-%d')
        },
        'resumo_geral': {
            'total_pagamentos': total_pagamentos,
            'valor_total': total_faturado,
            'ticket_medio_geral': total_faturado / total_pagamentos if total_pagamentos > 0 else 0
        },
        'por_status': 'stats_status',
        'pagamentos': dados_pagamentos[:10],
        'evolucao_temporal': 'evolucao_temporal',
        'pgts_atrasados': dados_atraso,
        'pgts_em_dia': dados_em_dia, # Limitar para não sobrecarregar
        'inadimplencia': cancelamentos['quantidade_cancelamento'],
        'pendentes': dados_pendente
    }
    
    return dashboard_data
    
def data_dashboard_corretor(data_ref, corretor_resp, database_path=None):
    from datetime import datetime, timedelta
    hoje = datetime.now().date()

    print(f"Data de hoje: {hoje}")

    ## Vendas dos dias no gap

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    cur.execute("""
        SELECT * FROM venda
                WHERE data_venda BETWEEN ? AND ?
                AND corretor_resp = ?
    """, (data_ref, hoje, corretor_resp))
    dados_venda= cur.fetchall()

    ##dados necessarios: #total de vendas, total por status, tempo medio entre entrada e saida, total por corretor:
    print(dados_venda)

    # Transformar os resultados em lista de dicionários
    vendas_formatadas = []
    for row in dados_venda:
        vendas_formatadas.append(dict(row))
    
    for row in cur.fetchall():
        dados_venda.append(dict(row))
    # Estatísticas por status
    cur.execute("""
        SELECT status, COUNT(*) as quantidade, 
               SUM(valor_venda) as valor_total, 
               AVG(valor_venda) as ticket_medio
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        AND corretor_resp = ?
        GROUP BY status
        ORDER BY quantidade DESC
    """, (data_ref, hoje, corretor_resp))
    
    stats_status = []
    for row in cur.fetchall():
        stats_status.append(dict(row))
    
    # Total geral de vendas
    total_vendas = sum(item['quantidade'] for item in stats_status)
    
    # Vendas por corretor
    cur.execute("""
        SELECT corretor_resp, COUNT(*) as quantidade, 
               SUM(valor_venda) as valor_total
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        GROUP BY corretor_resp
        ORDER BY quantidade DESC
    """, (data_ref, hoje))
    
    stats_corretor = []
    for row in cur.fetchall():
        stats_corretor.append(dict(row))
    
    # Evolução temporal (vendas por dia/semana/mês)
    cur.execute("""
        SELECT DATE(data_venda) as data, 
               COUNT(*) as quantidade,
               SUM(valor_venda) as valor_total
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        AND corretor_resp = ?
        GROUP BY DATE(data_venda)
        ORDER BY data
    """, (data_ref, hoje, corretor_resp))
    
    evolucao_temporal = []
    for row in cur.fetchall():
        evolucao_temporal.append(dict(row))
    
    conn.close()
    #tempo medio para o processo inteiro


    ## dados para pendentes do financeiro
    

    # Preparar dados para o dashboard
    dashboard_data = {
        'periodo': {
            'inicio': data_ref,
            'fim': hoje.strftime('%Y-%m-%d')
        },
        'resumo_geral': {
            'total_vendas': total_vendas,
            'valor_total': sum(item['valor_total'] or 0 for item in stats_status),
            'ticket_medio_geral': sum(item['valor_total'] or 0 for item in stats_status) / total_vendas if total_vendas > 0 else 0
        },
        'por_status': stats_status,
        'por_corretor': stats_corretor,
        'evolucao_temporal': evolucao_temporal,
        'vendas_detalhadas': vendas_formatadas[:20]  # Limitar para não sobrecarregar
    }
    
    return dashboard_data

def data_dashboard_vendas(data_ref, database_path=None):
    from datetime import datetime, timedelta
    hoje = datetime.now().date()

    print(f"Data de hoje: {hoje}")

    ## Vendas dos dias no gap

    conn = get_db_connection(database_path)
    cur = conn.cursor()


    ## selecionar o tipo de produto
    cur.execute(""" 
        SELECT tipo_produto, COUNT(*) as quantidade FROM venda
                WHERE data_venda BETWEEN ? AND ?
                GROUP BY tipo_produto
""",(data_ref, hoje))
    tipo_produto = []
    for row in cur.fetchall():
        tipo_produto.append(dict(row))
        print(tipo_produto)
    
    ##dados de vendas por corretor
    cur.execute("""
        SELECT corretor_resp, COUNT(*) as quantidade, 
               SUM(valor_venda) as valor_total
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        GROUP BY corretor_resp
        ORDER BY quantidade DESC
    """, (data_ref, hoje))
    
    stats_corretor = []
    for row in cur.fetchall():
        stats_corretor.append(dict(row))

    ##VALORES
    cur.execute("""
        SELECT status, COUNT(*) as quantidade, 
               SUM(valor_venda) as valor_total, 
               AVG(valor_venda) as ticket_medio
        FROM venda 
        WHERE data_venda BETWEEN ? AND ?
        GROUP BY status
        ORDER BY quantidade DESC
    """, (data_ref, hoje))
    
    stats_status = []
    for row in cur.fetchall():
        stats_status.append(dict(row))
    
    # Total geral de vendas
    total_vendas = sum(item['quantidade'] for item in stats_status)

    ## dados de evolução temporal
    cur.execute("""
        SELECT strftime('%Y-%m', data_venda), SUM(valor_venda) FROM venda
                WHERE data_venda BETWEEN ? AND ?
                GROUP BY strftime('%Y-%m', data_venda)
                ORDER BY strftime('%Y-%m', data_venda)
            """,(data_ref, hoje))
    evolucao_temporal = []
    for row in cur.fetchall():
        evolucao_temporal.append(dict(row))
    
    ##ultimas vendas
    cur.execute("""
        SELECT * FROM venda                
                WHERE data_venda BETWEEN ? AND ?
                ORDER BY data_venda DESC LIMIT 10
        """,(data_ref, hoje))
    ultimas_vendas = []
    for row in cur.fetchall():
        ultimas_vendas.append(dict(row))
    
    ##total de vidas no periodo
    cur.execute("""
        SELECT SUM(vidas) as total_vidas FROM venda
                WHERE data_venda BETWEEN ? AND ?
        """,(data_ref, hoje))
    total_vidas= cur.fetchone()
    cur.close()

    dashboard_data = {
        'periodo': {
            'inicio': data_ref,
            'fim': hoje.strftime('%Y-%m-%d')
        },
        'resumo_geral': {
            'total_vendas': total_vendas,
            'valor_total': sum(item['valor_total'] or 0 for item in stats_status),
            'ticket_medio_geral': sum(item['valor_total'] or 0 for item in stats_status) / total_vendas if total_vendas > 0 else 0
        },
        'por_corretor': stats_corretor,
        'evolucao_temporal': evolucao_temporal,
        'vendas_detalhadas': ultimas_vendas[:20]  # Limitar para não sobrecarregar
    }
    print(dashboard_data)
    return dashboard_data

def atualiza_atrasos(database_path=None):
    from datetime import datetime
    from flask import current_app
    from app import db

    if database_path is None:
        database_path = current_app.config.get('DATABASE', 'MHV_DB.db')

    conn = db.connect(database_path)
    conn.row_factory = db.Row
    cur = conn.cursor()

    hoje = datetime.now().date()
    print(f"Data de hoje: {hoje}")

    limites = {
        'Enviado ao cadastro': 1,
        'entrevista online enviada': 2,
        'entrevista agendada': 7,
        'enviado para financeiro': 3,
        'analise de declaração': 2,
        'geração de kit': 1,
        'em pendencia': 10,
        'nota emitida': 1,
    }

    cur.execute("""
        SELECT id, status, data_att_fase FROM venda 
        WHERE status NOT IN ('venda cancelada', 'contrato finalizado')
    """)

    rows = cur.fetchall()
    total_atrasadas = 0
    total_atualizadas = 0

    for row in rows:
        venda_proposta = row['id']
        status = (row['status'] or '').lower()
        data_atualizacao = row['data_att_fase']

        if not data_atualizacao:
            continue

        try:
            # Detecta formato de data
            if ' ' in data_atualizacao:
                data_atualizacao = datetime.fromisoformat(data_atualizacao).date()
            else:
                data_atualizacao = datetime.strptime(data_atualizacao, '%Y-%m-%d').date()

            dias = (hoje - data_atualizacao).days
            limite = limites.get(status)

            if limite is None:
                print(f"ℹ️ Status '{status}' sem limite definido, ignorando...")
                continue

            print(f"Venda {venda_proposta}: {dias} dias desde atualização (limite={limite})")

            if dias > limite:
                cur.execute("UPDATE venda SET em_atraso = ? WHERE id = ?", (1, venda_proposta))
                total_atrasadas += 1
            else:
                cur.execute("UPDATE venda SET em_atraso = ? WHERE id = ?", (0, venda_proposta))
                total_atualizadas += 1

        except Exception as e:
            print(f"❌ Erro ao processar venda {venda_proposta}: {e}")

    conn.commit()
    conn.close()

    print(f"✅ Atualização concluída: {total_atrasadas} atrasadas, {total_atualizadas} dentro do prazo.")

def get_corretoras_cnt(nome_corretora, data_ref, data_entrada, database_path=None):
    """
    Retorna um dicionário:
      { 'resultados_dic': [ {linha1}, {linha2}, ... ], 'corretora': nome_corretora }
    Aceita data_ref/data_entrada como date/datetime/str.
    """
    from datetime import date, datetime

    def _to_date_str(d):
        if d is None:
            return None
        if isinstance(d, datetime):
            return d.date().strftime('%Y-%m-%d')
        if isinstance(d, date):
            return d.strftime('%Y-%m-%d')
        return str(d)
    
    dados_corretora= get_extend_corretoras_ext(nome_corretora)
    vitalicia = dados_corretora.get('vitalicia')
    print (vitalicia)

    data_ref_s = _to_date_str(data_ref)
    data_entrada_s = _to_date_str(data_entrada)

    nome_corretora = (nome_corretora or '').strip()
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    try:
        resultados = []
        if nome_corretora.lower() in ('todas', ''):
            corretoras = get_corretoras_ext(database_path)
            if not corretoras:
                resultados = []
            else:
                placeholders = ','.join('?' for _ in corretoras)
                query = f"""
                     SELECT v.*
            FROM venda v
            WHERE v.corretor_resp IN ({placeholders})
              AND v.data_venda BETWEEN ? AND ?
              AND EXISTS (
                  SELECT 1 
                  FROM beneficiarios o 
                  WHERE o.sNumeroCNT = v.numero_contrato 
                  AND o.sMotivoCancelamentoTIT IS NULL
              )
                """
                params = tuple(corretoras) + (data_entrada_s, data_ref_s)
                cur.execute(query, params)
                resultados = cur.fetchall()

        elif vitalicia:
            query = """
                    SELECT v.*
            FROM venda v
            WHERE v.corretor_resp = ?
              AND EXISTS (
                  SELECT 1 
                  FROM beneficiarios o 
                  WHERE o.sNumeroCNT = v.numero_contrato 
                  AND o.sMotivoCancelamentoTIT IS NULL)
                """
            cur.execute(query, (nome_corretora,))
            resultados = cur.fetchall()

        # converter resultados para lista de dicts
        resultados_list = []
        if resultados:
            # se cursor tiver descrição e rows forem tuplas, usar zip; db.Row -> dict(row) funciona
            col_names = [d[0] for d in cur.description] if cur.description else []
            for row in resultados:
                if hasattr(row, 'keys'):
                    resultados_list.append(dict(row))
                else:
                    resultados_list.append(dict(zip(col_names, row)))

        return {'resultados_dic': resultados_list, 'corretora': nome_corretora or 'Todas'}
    finally:
        cur.close()
        conn.close()

def get_corretoras_ext(database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    # usa 1/0 para booleano no sqlite
    cur.execute("SELECT nome_corretora FROM corretora_ext WHERE corretora_ativa = 1")
    corretora = cur.fetchall()
    cur.close()
    conn.close()
            
    return corretora

def get_extend_corretoras_ext(corretora, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    if corretora == 'Todas':
        cur.execute("SELECT * FROM corretora_ext WHERE corretora_ativa = 1")
    else:
        cur.execute("SELECT * FROM corretora_ext WHERE nome_corretora = ? AND corretora_ativa = 1", (corretora,))
    
    rows = cur.fetchall()
    cur.close()
    conn.close()

    # Se encontrou resultados, retorna o PRIMEIRO como dicionário
    if rows:
        if hasattr(rows[0], 'keys'):  # Se já é db.Row (que se comporta como dict)
            return dict(rows[0])      # Converte para dict normal
        else:                         # Se é tupla
            col_names = [description[0] for description in cur.description]
            return dict(zip(col_names, rows[0]))
    
    # Retorna dict vazio se não encontrou
    return {}

def cadastrar_corretora(dados, database_path=None):
    print(dados)
    from ..verifix import verificar_injection
    from datetime import datetime
    nome= dados.get('nome')
    cnpj= dados.get('cnpj')
    parcela1= dados.get('parcela1')
    parcela2= dados.get('parcela2')
    parcela3= dados.get('parcela3')
    vitalicia= dados.get('vitalicia')
    data_cadastro = datetime.now().strftime('%Y-%m-%d')
    corretora_ativa= True
    #data_cadastro = dados.get('data_cadastro')
    
    print(f"nome:{nome},cnpj{cnpj},data:{data_cadastro}")

    if verificar_injection([nome, cnpj, parcela1, parcela2, parcela3, vitalicia]):
        return False

    if data_cadastro:
            from datetime import datetime
            data_cadastro = datetime.now().strftime('%Y-%m-%d')
            try:
                conn= get_db_connection(database_path)
                cur= conn.cursor()
                print("tentando acessar os dados para escrecer no banco")
                cur.execute("""
                INSERT INTO corretora_ext(nome_corretora,data_cadastro,corretora_ativa,cnpj, parcela1,parcela2,parcela3,vitalicia)
                            VALUES(?,?,?,?,?,?,?,?)
                """, (nome,data_cadastro,corretora_ativa,cnpj, parcela1,parcela2,parcela3, vitalicia))
                conn.commit()
                conn.close()
                return True
            except Exception as e:
                print(f"Erro ao cadastrar corretora: {e}")
                return False
    
def user_preference(preferencia,user_id, database_path= None):
    conn= get_db_connection(database_path)
    cur= conn.cursor()
    try:    
        cur.execute("""
            UPDATE usuarios SET preferencias_wpp = ? WHERE id = ?;
        """,(preferencia, user_id))

        conn.commit()
        conn.close()

    except Exception as e:
        print("erro:",e)

def get_user_preference(user_id):
     conn = get_db_connection()
     cur = conn.cursor()
     cur.execute("SELECT preferencias_wpp FROM usuarios WHERE id = ?", (user_id,))
     result = cur.fetchone()
     conn.close()
        
     preferencia = result[0] if result and result[0] else None
     
     return preferencia
        
def get_relatorio_cancelamento_boletos(data_inicial, data_final, database_path=None):
    conn = get_db_connection()
    cur = conn.cursor()
    
    try:
        cur.execute("""
            WITH validos AS (
                SELECT sNumeroCNT
                FROM beneficiarios
                GROUP BY sNumeroCNT
                HAVING SUM(
                    CASE 
                        WHEN 
                            date(substr(dExclusaoUSR, 7, 4) || '-' || 
                                 substr(dExclusaoUSR, 4, 2) || '-' || 
                                 substr(dExclusaoUSR, 1, 2))
                            BETWEEN date(?) AND date(?)
                            AND sDescricaoCancTit <> 'Inadimpl?cia'
                        THEN 0 ELSE 1
                    END
                ) = 0
            ),
            primeiro_registro AS (
                SELECT sNumeroCNT,
                       sCodigoUSR,
                       sNomeUSR,
                       '',
                       cPrecoPRD,
                       sDescricaoCancUsu,
                       dExclusao,
                       dExclusaoUSR,
                       sDescricaoCancTit AS cancelamentos,
                       ROW_NUMBER() OVER (PARTITION BY sNumeroCNT ORDER BY sNumeroCNT DESC) AS rn
                FROM beneficiarios
                WHERE sNumeroCNT IN (SELECT sNumeroCNT FROM validos)
            )
            SELECT sNumeroCNT,
                   sCodigoUSR,
                   sNomeUSR,
                   '',
                   cPrecoPRD,
                   sDescricaoCancUsu,
                   dExclusao,
                   dExclusaoUSR,
                   cancelamentos
            FROM primeiro_registro
            WHERE rn = 1;
        """, (data_inicial, data_final))
        
        rows = cur.fetchall()
        return rows
        
    except Exception as e:
        print(f"Erro na consulta: {e}")
        return []
    finally:
        # Garante que a conexão será fechada
        cur.close()
        conn.close()

def criar_tabela_cancelar_boleto(dados, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        # 1️⃣ Cria a tabela caso não exista
        cur.execute("""
            CREATE TABLE IF NOT EXISTS boletos_a_cancelar (
                sNumeroCNT TEXT PRIMARY KEY,
                sCodigoUSR TEXT,
                sNomeUSR TEXT,
                campo_vazio TEXT,
                cPrecoPRD REAL,
                sDescricaoCancUsu TEXT,
                dExclusao TEXT,
                dExclusaoUSR TEXT,
                cancelamentos TEXT,
                pago BOOLEAN DEFAULT 0,
                update_date TEXT
            );
        """)

        # 2️⃣ Insere registros sem duplicar
        cur.executemany("""
            INSERT OR IGNORE INTO boletos_a_cancelar (
                sNumeroCNT, sCodigoUSR, sNomeUSR, campo_vazio,
                cPrecoPRD, sDescricaoCancUsu, dExclusao, dExclusaoUSR, cancelamentos
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, dados)

        conn.commit()
        print(f"{len(dados)} registros processados com sucesso.")
        
    except Exception as e:
        print(f"Erro ao criar tabela: {e}")
        conn.rollback()
    finally:
        cur.close()
        conn.close()

def get_cancelamentos(numero_contato, data_inicial, data_final, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        if not numero_contato:
            cur.execute("""
                SELECT * FROM boletos_a_cancelar
                WHERE date(substr(dExclusaoUSR, 7, 4) || '-' || 
                          substr(dExclusaoUSR, 4, 2) || '-' || 
                          substr(dExclusaoUSR, 1, 2))
                BETWEEN date(?) AND date(?)
            """, (data_inicial, data_final))
            dados = cur.fetchall()
        else:
            # CORREÇÃO: Use parâmetros em vez de f-string
            cur.execute("""
                SELECT * FROM boletos_a_cancelar
                WHERE sNumeroCNT = ?
            """, (numero_contato,))
            dados = cur.fetchone()
            
        return dados
        
    except Exception as e:
        print(f"Erro na consulta: {e}")
        return None
    finally:
        cur.close()
        conn.close()

def alterar_registro_cancelamento(numero_contrato, database_path=None):
    print("Tentando alterar info de registro")
    print('Valor do contrato:', numero_contrato)
    
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        hoje = datetime.now().date()
        
        # CORREÇÃO: Use parâmetros em vez de f-string
        cur.execute("""
            UPDATE boletos_a_cancelar 
            SET pago = 1, update_date = ?
            WHERE sNumeroCNT = ?
        """, (str(hoje), numero_contrato))
        
        conn.commit()
        print("Registro atualizado com sucesso!")
        
    except Exception as e:
        print(f"Erro ao atualizar registro: {e}")
        conn.rollback()
    finally:
        cur.close()
        conn.close()

def delete_registros_antigos(database_path=None, limite=7):
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        data_limite = (datetime.now() - timedelta(days=limite)).date()
        
        cur.execute("""
            DELETE FROM boletos_a_cancelar 
            WHERE update_date < ?
        """, (str(data_limite),))
        
        conn.commit()
        print(f"Registros antigos anteriores a {data_limite} removidos.")
        
    except Exception as e:
        print(f"Erro ao deletar registros: {e}")
        conn.rollback()
    finally:
        cur.close()
        conn.close()

def get_idades(idade, plano, database_path=None):
    print("dados recebidos: ", idade, plano)

    conn = get_db_connection(database_path)
    cur = conn.cursor()

    try:
        cur.execute("""
            SELECT pp.valor
            FROM precos_plano pp
            INNER JOIN planos p ON pp.plano_id = p.id
            INNER JOIN faixas_etarias f ON pp.faixa_id = f.id
            WHERE LOWER(p.nome_plano) = LOWER(?)
              AND ? BETWEEN f.idade_min_ref AND f.idade_max_ref;
        """, (plano, idade))

        row = cur.fetchone()
        return row["valor"] if row else None

    finally:
        conn.close()

def listar_planos(database_path=None):

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    try:
        cur.execute("""
        SELECT nome_plano from planos
    """) 
        
        nome= cur.fetchall()

        return nome

    except Exception as e:
        print(f"Erro na consulta: {e}")
        return []
    finally:
        # Garante que a conexão será fechada
        cur.close()
        conn.close()

def get_titular_dependente(cpf,database_path= None):
   
    conn = get_db_connection(database_path)
    # IMPORTANTE: Configurar para retornar dicionários
    conn.row_factory = db.Row
    cur = conn.cursor()
    
    print("cpf recebido: ", cpf)

    try:
        # Buscar como titular
        cur.execute("SELECT * FROM titulares WHERE cpf = ?", (cpf,))
        resultado = cur.fetchone()
        
        if resultado:
            # Converter Row para dicionário e adicionar tipo_pessoa
            resultado_dict = dict(resultado)
            resultado_dict['tipo_pessoa'] = 'titular'
            return resultado_dict
        else:
            # Buscar como dependente
            cur.execute("SELECT * FROM dependentes WHERE cpf = ?", (cpf,))
            resultado = cur.fetchone()
            
            if resultado:
                resultado_dict = dict(resultado)
                resultado_dict['tipo_pessoa'] = 'dependente'
                return resultado_dict
            
            return None
            
    except Exception as e:
        print(f"Erro ao buscar pessoa: {e}")
        return None
    finally:
        conn.close()

# No arquivo enfermagem.py, remova a linha problemática e defina a função localmente:

def criar_tabelas_patologias(database_path):
    """Cria as tabelas necessárias para o sistema de patologias"""
    
    conn = db.connect(database_path)
    cursor = conn.cursor()
    
    # Tabela de patologias MODIFICADA - apenas um registro por pessoa
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS patologias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titular_id INTEGER NULL,
            dependente_id INTEGER NULL,
            tipo_pessoa TEXT NOT NULL,
            
            -- Todas as doenças em um único campo (JSON)
            patologias_json TEXT NOT NULL DEFAULT '{}',
            
            -- CID principal (o mais grave)
            cid_principal TEXT,
            
            -- Risco calculado
            grau_risco TEXT,
            pontuacao_risco INTEGER DEFAULT 0,
            
            -- Data
            data_declaracao TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            data_atualizacao TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            
            -- Constraints
            CHECK (
                (titular_id IS NOT NULL AND dependente_id IS NULL) OR 
                (titular_id IS NULL AND dependente_id IS NOT NULL)
            )
        )
    ''')
    
    # Criar índices
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_patologias_titular ON patologias(titular_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_patologias_dependente ON patologias(dependente_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_patologias_risco ON patologias(grau_risco)')
    
    conn.commit()
    conn.close()
    print("✅ Tabelas criadas com sucesso!")

def get_entrevista_info(id, tipo_pessoa, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    print("dados recebidos: ", tipo_pessoa, id)

    if tipo_pessoa.lower() == 'titular':
        cur.execute("""
            SELECT * FROM patologias WHERE titular_id = ?
        """, (id,))
    else:
        cur.execute("""
            SELECT * FROM patologias WHERE dependente_id = ?
        """, (id,))
    
    # Se você configurou row_factory como db.Row, pode usar:
    dados = cur.fetchall()
    
    # Debug: mostrar o que retornou
    print(f"DEBUG - Total de registros encontrados: {len(dados)}")
    
    if not dados:
        conn.close()
        return None
    
    # Converter para lista de dicionários
    resultados = []
    for row in dados:
        # Se row_factory é db.Row, converta para dict
        if hasattr(row, 'keys'):
            resultados.append(dict(row))
        else:
            # Se for tupla, precisamos saber os nomes das colunas
            colunas = [desc[0] for desc in cur.description]
            resultados.append(dict(zip(colunas, row)))
    
    conn.close()
    
    # Retornar o primeiro resultado (se houver)
    if resultados:
        # Debug: mostrar primeiro resultado
        print(f"DEBUG - Primeiro resultado: {resultados[0]}")
        return resultados[0]  # Retorna apenas o primeiro registro
    
    return None

def alterar_cnt(proposta, database_path=None):
    conn = get_db_connection(database_path)
    cur=conn.cursor()
    try:
        cur.execute("""
            UPDATE venda SET status= 'analise de declaração' WHERE id= ?;
        """,(proposta,))
        conn.commit()
        conn.close()
    except Exception as e:
        print ("erro: ", e)

def get_credenciadas(buscar,database_path= None):
    conn= get_db_connection(database_path)
    cur= conn.cursor()
    if buscar:
        cur.execute("""
        SELECT * FROM clinicas
            WHERE nome LIKE ?
    """, (f"%{buscar}%",))
    else:
        cur.execute("""
            SELECT * FROM clinicas
        """)
    dados= cur.fetchall()

    return dados

def post_amatiss_aut(data, database_path=None):
    from ..verifix import verificar_injection
    if verificar_injection(data):
        return False

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    app_user_id= data.get('app_user_id')
    
    try:
        resultado= verificar_last_auth(app_user_id)
        
        if resultado:
            # UPDATE
            registro_id = resultado[0]
            cur.execute("""
                UPDATE autorizacoes 
                SET token_auth = ?,
                    time_stamp_auth = ?,
                    nome_beneficiario = ?,
                    card_beneficiario = ?,
                    latitude_usuario = ?,
                    longitude_usuario = ?,
                    updated_at = datetime('now')
                WHERE id = ?
            """, (
                data.get('token_auth'),
                data.get('time_stamp_auth'),
                data.get('nome_beneficiario'),
                data.get('card_beneficiario'),
                data.get('latitude_usuario'),
                data.get('longitude_usuario'),
                registro_id
            ))
            print(f"UPDATE realizado no registro ID: {registro_id}")
        else:
            # INSERT
            cur.execute("""
                INSERT INTO autorizacoes 
                (app_user_id, token_auth, time_stamp_auth, nome_beneficiario, 
                 card_beneficiario, latitude_usuario, longitude_usuario)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                data.get('app_user_id'),
                data.get('token_auth'),
                data.get('time_stamp_auth'),
                data.get('nome_beneficiario'),
                data.get('card_beneficiario'),
                data.get('latitude_usuario'),
                data.get('longitude_usuario')
            ))
            print("INSERT realizado - novo registro criado")
        
        conn.commit()
        return True
        
    except Exception as e:
        print(f"Erro ao processar autorização: {e}")
        conn.rollback()
        return False
    finally:
        conn.close()

def verificar_last_auth(app_user_id, database_path=None):
    """Função apenas para verificação (mantida para compatibilidade)"""
    from ..verifix import verificar_injection
    if verificar_injection(app_user_id):
        return None

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("""
        SELECT id FROM autorizacoes
        WHERE app_user_id = ?
        AND datetime(created_at) >= datetime('now', '-30 minutes') 
        AND amatiss_id IS NULL
        ORDER BY created_at DESC
        LIMIT 1
    """, (app_user_id,))
    
    resultado = cur.fetchone()
    conn.close()
    
    return resultado  # True se existe, False se não

def verificar_last_auth_by_token(token_auth, database_path=None):
    """Função apenas para verificação (mantida para compatibilidade)"""
    from ..verifix import verificar_injection
    if verificar_injection(token_auth):
        return None

    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("""
        SELECT id FROM autorizacoes
        WHERE token_auth = ?
        AND datetime(created_at) >= datetime('now', '-30 minutes') 
        AND amatiss_id IS NULL
        ORDER BY created_at DESC
        LIMIT 1
    """, (token_auth,))
    
    resultado = cur.fetchone()
    conn.close()
    
    return resultado  # True se existe, False se não


def get_info_cancelamento(proposta_id, database_path=None):
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
            SELECT vidas, corretor_resp, valor_venda FROM venda
                WHERE numero_proposta= ?
    """, (proposta_id,))

    dados = cur.fetchone()
    print("dados recebidos", dados)
    dados= dict(dados) if dados else None
    return dados


def get_last_proposta(corretor_resp, plano_tipo, database_path=None):

    """Retorna a última `numero_proposta` para um `corretor_resp`,
    ignorando propostas cujo `numero_proposta` começa com letra.

    A consulta ordena pelo valor numérico de `numero_proposta` (maior primeiro)
    e retorna o primeiro resultado. Usa `substr` para checar o primeiro
    caractere e evitar valores que comecem por A-Z ou a-z.
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    print("dados recebidos: ", corretor_resp, plano_tipo)

    try:
        # Se plano_tipo foi fornecido, filtra por ele
        if plano_tipo and plano_tipo.strip():
            query = """
                SELECT numero_proposta 
                FROM venda 
                WHERE 
                    corretor_resp = ? 
                    AND tipo_contrato = ?
                    AND NOT (
                        (substr(numero_proposta, 1, 1) BETWEEN 'A' AND 'Z')
                        OR (substr(numero_proposta, 1, 1) BETWEEN 'a' AND 'z')
                    )
                ORDER BY CAST(numero_proposta AS INTEGER) DESC
                LIMIT 1
            """
            params = (corretor_resp, plano_tipo,)
        else:
            # Sem filtro de plano, busca a última proposta do corretor
            query = """
                SELECT numero_proposta
                FROM venda
                WHERE corretor_resp = ?
                  AND NOT (
                      (substr(numero_proposta, 1, 1) BETWEEN 'A' AND 'Z')
                      OR (substr(numero_proposta, 1, 1) BETWEEN 'a' AND 'z')
                  )
                ORDER BY CAST(numero_proposta AS INTEGER) DESC
                LIMIT 1
            """
            params = (corretor_resp,)
        
        cur.execute(query, params)
        row = cur.fetchone()
        
        if row:
            numero = row['numero_proposta']
            print(f"✅ Última proposta encontrada: {numero}")
            return numero
        else:
            print(f"⚠️ Nenhuma proposta encontrada para {corretor_resp}")
            return None
            
    except Exception as e:
        print(f"❌ Erro ao buscar última proposta: {e}")
        return None
    finally:
        conn.close()

def post_autorizar_tiss(data, database_path=None):
    """
    Insere/Atualiza autorização TISS
    """
    import json
    from ..verifix import verificar_injection
    
    try:
        # Se data for string, converter para dicionário
        if isinstance(data, str):
            print(f"Convertendo string para dict: {data[:100]}...")
            try:
                data = json.loads(data)
            except json.JSONDecodeError as e:
                print(f"Erro ao decodificar JSON: {e}")
                # Tenta limpar a string
                data = data.replace("'", '"')
                data = json.loads(data)
        
        print(f"Dados recebidos (tipo: {type(data)}): {data}")
        
        print(data)
        # OS DADOS ESTÃO DENTRO DE 'aut_data'!
        # Extrair os dados reais
        aut_data = data
        if not aut_data:
            print("Erro: Dados não contêm 'aut_data'")
            return False
        
        print(f"Dados da autorização: {aut_data}")

        if verificar_injection(aut_data):
            print("Entrada suspeita detectada em post_autorizar_tiss")
            return False
        
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        # Agora acesse os dados de aut_data
        token = aut_data.get('user_token')
        id_clinica = aut_data.get('id_clinica', '')
        nome_clinica = aut_data.get('nome_clinica', '')
        
        # Serviços está dentro de aut_data
        servicos = aut_data.get('servicos', [])
        
        # Pegar código e descrição do primeiro serviço
        codigo_tuss = ''
        exame = ''
        
        if servicos and len(servicos) > 0:
            primeiro_servico = servicos[0]
            codigo_tuss = primeiro_servico.get('codigo', '')
            exame = primeiro_servico.get('descricao', '')
        
        auth_clinica = 'auth'
        
        print(f"Token: {token}")
        print(f"ID Clínica: {id_clinica}")
        print(f"Nome Clínica: {nome_clinica}")
        print(f"Código TUSS: {codigo_tuss}")
        print(f"Exame: {exame}")
        
        # Verificar se token existe
        if not token:
            print("Erro: Token não encontrado")
            return False
        
        # Primeiro verificar se a autorização já existe
        autorizacao_existe= verificar_last_auth_by_token(token)
        if autorizacao_existe:
            # UPDATE
            print("atualizando tabela")
            cur.execute("""
                UPDATE autorizacoes
                SET amatiss_id = ?, 
                    clinica_id = ?, 
                    nome_clinica = ?,
                    exame_solicitado = ?, 
                    codigo_tuss = ?,
                    auth_clinica = ?,
                    updated_at = datetime('now')
                WHERE token_auth = ?
            """, (
                id_clinica,      # amatiss_id
                id_clinica,      # clinica_id
                nome_clinica,    # nome_clinica
                exame,           # exame_solicitado
                codigo_tuss,     # codigo_tuss
                auth_clinica,    # auth_clinica
                token            # WHERE token_auth
            ))
            print(f"Autorização atualizada para token: {token}")
        
        conn.commit()
        cur.close()
        conn.close()
        
        return True
        
    except Exception as e:
        print(f"Erro em post_autorizar_tiss: {e}")
        import traceback
        traceback.print_exc()
        raise

def get_loc_clinica(id_amatiss, database_path= None):
    from ..verifix import verificar_injection
    if verificar_injection(id_amatiss):
        return None

    conn= get_db_connection(database_path)
    cur= conn.cursor()

    cur.execute("""
        SELECT latitude, logitude FROM clinicas 
                WHERE id_amatiss = ?
    """, (id_amatiss,))

    resultado= cur.fetchone()
    return dict(resultado) if resultado else None

def get_geoloc_by_token(token, database_path= None):
    from ..verifix import verificar_injection
    if verificar_injection(token):
        return None

    conn= get_db_connection(database_path)
    cur= conn.cursor()

    cur.execute("""
        SELECT latitude_usuario,longitude_usuario FROM autorizacoes
                WHERE token_auth = ?
    """, (token,))

    resultado= cur.fetchone()
    return dict(resultado) if resultado else None


def post_registrar_push(data, ip_origem, database_path=None):
    """
    Registra o dispositivo do app.

    Args:
        data: dict com push_token, user_app_id, device_identifier e metadados do dispositivo
        ip_origem: IP de origem da requisição
        database_path: Caminho do banco de dados (opcional)

    Returns:
          dict: {'success': True, 'id': id_registro, 'action': 'insert'|'exists_same_device'|'device_conflict'}
              ou {'success': False, 'error': mensagem}
    """
    from ..verifix import verificar_injection
    if verificar_injection([data, ip_origem]):
        return {'success': False, 'error': 'Entrada inválida detectada'}

    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()

        # Garantir tabela
        cur.execute("""
            CREATE TABLE IF NOT EXISTS push_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                push_token TEXT UNIQUE,
                user_app_id TEXT,
                platform TEXT,
                device_model TEXT,
                device_brand TEXT,
                device_identifier TEXT,
                android_id TEXT,
                unique_id TEXT,
                device_id TEXT,
                phone_id TEXT,
                installation_id TEXT,
                flow TEXT,
                id_source TEXT,
                os_version TEXT,
                app_version TEXT,
                build_number TEXT,
                session_token TEXT,
                ip_origem TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME
            )
        """)

        # Garantir coluna user_app_id em bancos já existentes
        cur.execute("PRAGMA table_info(push_tokens)")
        colunas = {row['name'] for row in cur.fetchall()}
        if 'user_app_id' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN user_app_id TEXT")
        if 'device_identifier' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN device_identifier TEXT")
        if 'android_id' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN android_id TEXT")
        if 'unique_id' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN unique_id TEXT")
        if 'device_id' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN device_id TEXT")
        if 'phone_id' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN phone_id TEXT")
        if 'installation_id' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN installation_id TEXT")
        if 'flow' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN flow TEXT")
        if 'id_source' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN id_source TEXT")
        if 'os_version' not in colunas:
            cur.execute("ALTER TABLE push_tokens ADD COLUMN os_version TEXT")

        push_token = data.get('push_token')
        user_app_id = data.get('user_app_id')
        device_identifier = data.get('device_identifier')

        if not user_app_id:
            conn.close()
            return {'success': False, 'error': 'user_app_id não informado'}

        if not device_identifier:
            conn.close()
            return {'success': False, 'error': 'device_identifier não informado'}

        # Regra de negócio: o usuário já possui outro dispositivo registrado.
        cur.execute("""
            SELECT id, device_identifier, device_model, platform
            FROM push_tokens
            WHERE user_app_id = ?
              AND device_identifier IS NOT NULL
              AND device_identifier <> ?
            ORDER BY COALESCE(updated_at, created_at) DESC
            LIMIT 1
        """, (user_app_id, device_identifier))
        conflito_dispositivo = cur.fetchone()

        if conflito_dispositivo:
            conn.close()
            return {
                'success': True,
                'action': 'device_conflict',
                'registered_device_id': conflito_dispositivo['device_identifier'],
                'registered_device_model': conflito_dispositivo['device_model'],
                'registered_platform': conflito_dispositivo['platform']
            }

        existente = None
        if push_token:
            cur.execute("SELECT id FROM push_tokens WHERE push_token = ?", (push_token,))
            existente = cur.fetchone()

        # Se não houver push token (ex: pré-login), tenta localizar pelo par usuário+dispositivo.
        if not existente:
            cur.execute("""
                SELECT id
                FROM push_tokens
                WHERE user_app_id = ?
                  AND device_identifier = ?
                LIMIT 1
            """, (user_app_id, device_identifier))
            existente = cur.fetchone()

        if existente:
            registro_id = existente['id']
            action = 'exists_same_device'
        else:
            cur.execute("""
                INSERT INTO push_tokens (
                    push_token,
                    user_app_id,
                    platform,
                    device_model,
                    device_brand,
                    device_identifier,
                    android_id,
                    unique_id,
                    device_id,
                    phone_id,
                    installation_id,
                    flow,
                    id_source,
                    os_version,
                    app_version,
                    build_number,
                    session_token,
                    ip_origem,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """, (
                push_token,
                user_app_id,
                data.get('platform'),
                data.get('device_model'),
                data.get('device_brand'),
                device_identifier,
                data.get('android_id'),
                data.get('unique_id'),
                data.get('device_id'),
                data.get('phone_id'),
                data.get('installation_id'),
                data.get('flow'),
                data.get('id_source'),
                data.get('os_version'),
                data.get('app_version'),
                data.get('build_number'),
                data.get('session_token'),
                ip_origem
            ))
            registro_id = cur.lastrowid
            action = 'insert'

        conn.commit()
        conn.close()

        return {'success': True, 'id': registro_id, 'action': action}

    except db.Error as e:
        print(f"[post_registrar_push] ❌ Erro SQLite: {e}")
        return {'success': False, 'error': f'Erro no banco de dados: {str(e)}'}
    except Exception as e:
        print(f"[post_registrar_push] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': f'Erro inesperado: {str(e)}'}


def get_clinica_info(clinica_id, database_path=None):
    """Busca informações completas de uma clínica"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("""
        SELECT * FROM clinicas WHERE id = ?
    """, (clinica_id,))
    
    clinica = cur.fetchone()
    conn.close()
    return dict(clinica) if clinica else None


def get_clinica_especialidades(clinica_id, database_path=None):
    """Busca as especialidades de uma clínica"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("""
        SELECT e.id, e.nome 
        FROM especialidades e
        INNER JOIN clinica_especialidade ce ON e.id = ce.especialidade_id
        WHERE ce.clinica_id = ?
        ORDER BY e.nome
    """, (clinica_id,))
    
    especialidades = cur.fetchall()
    conn.close()
    return [dict(row) for row in especialidades] if especialidades else []


def get_todas_especialidades(database_path=None):
    """Busca todas as especialidades disponíveis"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("SELECT id, nome FROM especialidades ORDER BY nome")
    
    especialidades = cur.fetchall()
    conn.close()
    return [dict(row) for row in especialidades] if especialidades else []


def atualizar_clinica(clinica_id, dados, database_path=None):
    """Atualiza informações da clínica"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        cur.execute("""
            UPDATE clinicas 
            SET nome = ?, endereco = ?, telefone = ?, 
                horario_funcionamento = ?, bloco_id = ?, 
                latitude = ?, logitude = ?, status = ?
            WHERE id = ?
        """, (
            dados.get('nome'),
            dados.get('endereco'),
            dados.get('telefone'),
            dados.get('horario_funcionamento'),
            dados.get('bloco_id'),
            dados.get('latitude'),
            dados.get('logitude'),
            dados.get('status'),
            clinica_id
        ))
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        conn.rollback()
        conn.close()
        print(f"Erro ao atualizar clínica: {e}")
        raise


def adicionar_especialidade_clinica(clinica_id, especialidade_id, database_path=None):
    """Adiciona uma especialidade à clínica"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        # Verificar se já existe
        cur.execute("""
            SELECT clinica_id FROM clinica_especialidade 
            WHERE clinica_id = ? AND especialidade_id = ?
        """, (clinica_id, especialidade_id))
        
        if cur.fetchone():
            conn.close()
            return False  # Já existe
        
        cur.execute("""
            INSERT INTO clinica_especialidade (clinica_id, especialidade_id)
            VALUES (?, ?)
        """, (clinica_id, especialidade_id))
        
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        conn.rollback()
        conn.close()
        print(f"Erro ao adicionar especialidade: {e}")
        raise


def remover_especialidade_clinica(clinica_id, especialidade_id, database_path=None):
    """Remove uma especialidade da clínica"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    try:
        cur.execute("""
            DELETE FROM clinica_especialidade 
            WHERE clinica_id = ? AND especialidade_id = ?
        """, (clinica_id, especialidade_id))
        
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        conn.rollback()
        conn.close()
        print(f"Erro ao remover especialidade: {e}")
        raise


def listar_clinicas(database_path=None):
    """Lista todas as clínicas"""
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    
    cur.execute("SELECT id, nome, status FROM clinicas ORDER BY nome")
    
    clinicas = cur.fetchall()
    conn.close()
    return [dict(row) for row in clinicas] if clinicas else []


def get_proximo_bloco_id(database_path=None):
    """Retorna o próximo bloco_id numérico disponível."""
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    cur.execute("""
        SELECT MAX(CAST(bloco_id AS INTEGER))
        FROM clinicas
        WHERE bloco_id GLOB '[0-9]*'
    """)

    row = cur.fetchone()
    conn.close()

    try:
        max_id = int(row[0]) if row and row[0] is not None else 0
    except (ValueError, TypeError):
        max_id = 0

    return str(max_id + 1)


def adicionar_clinica(dados, especialidades_ids=None, especialidades_novas=None, database_path=None):
    """Adiciona uma clínica e associa especialidades."""
    conn = get_db_connection(database_path)
    cur = conn.cursor()

    try:
        cur.execute("PRAGMA table_info(clinicas)")
        colunas_existentes = {row[1] for row in cur.fetchall()}

        campos = {
            'nome': dados.get('nome'),
            'endereco': dados.get('endereco'),
            'telefone': dados.get('telefone'),
            'horario_funcionamento': dados.get('horario_funcionamento'),
            'bloco_id': dados.get('bloco_id'),
            'latitude': dados.get('latitude'),
            'logitude': dados.get('logitude'),
            'status': dados.get('status'),
        }

        colunas = [col for col in campos.keys() if col in colunas_existentes]
        valores = [campos[col] for col in colunas]

        if not colunas:
            raise RuntimeError("Tabela clinicas sem colunas esperadas.")

        placeholders = ", ".join(["?"] * len(colunas))
        colunas_sql = ", ".join(colunas)

        cur.execute(
            f"INSERT INTO clinicas ({colunas_sql}) VALUES ({placeholders})",
            valores
        )
        clinica_id = cur.lastrowid

        if not clinica_id:
            raise RuntimeError("Falha ao inserir clínica.")

        especialidades_ids = especialidades_ids or []
        especialidades_novas = especialidades_novas or []

        for especialidade_id in especialidades_ids:
            cur.execute(
                """
                INSERT OR IGNORE INTO clinica_especialidade (clinica_id, especialidade_id)
                VALUES (?, ?)
                """,
                (clinica_id, especialidade_id)
            )

        for nome in especialidades_novas:
            nome_limpo = (nome or '').strip()
            if not nome_limpo:
                continue
            cur.execute(
                "INSERT OR IGNORE INTO especialidades (nome) VALUES (?)",
                (nome_limpo,)
            )
            cur.execute("SELECT id FROM especialidades WHERE nome = ?", (nome_limpo,))
            row = cur.fetchone()
            if row:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO clinica_especialidade (clinica_id, especialidade_id)
                    VALUES (?, ?)
                    """,
                    (clinica_id, row[0])
                )

        conn.commit()
        conn.close()
        return clinica_id
    except Exception as e:
        conn.rollback()
        conn.close()
        print(f"Erro ao adicionar clínica: {e}")
        raise


def get_autorizacoes_by_card(card_beneficiario, database_path=None):
    """
    Busca todas as autorizações de exames de um beneficiário pelo número da carteirinha.
    
    Args:
        card_beneficiario: Número da carteirinha do beneficiário
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        list: Lista de dicionários com as autorizações ou lista vazia
    """
    from ..verifix import verificar_injection
    if verificar_injection(card_beneficiario):
        return []

    print(f"[get_autorizacoes_by_card] Buscando autorizações para card: {card_beneficiario}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        cur.execute("""
            SELECT 
                id,
                id_app,
                card_beneficiario,
                nome_beneficiario,
                nome_exame,
                timestamp_solicitacao,
                data_hora_registro,
                status,
                motivo_rejeicao,
                protocolo_sig
            FROM autorizacoes_exames
            WHERE card_beneficiario = ?
            ORDER BY data_hora_registro DESC
        """, (card_beneficiario,))
        
        resultados = cur.fetchall()
        conn.close()
        
        if not resultados:
            print(f"[get_autorizacoes_by_card] Nenhuma autorização encontrada para card: {card_beneficiario}")
            return []
        
        # Converter para lista de dicionários
        autorizacoes = [dict(row) for row in resultados]
        
        print(f"[get_autorizacoes_by_card] ✅ Encontradas {len(autorizacoes)} autorizações")
        
        return autorizacoes
        
    except db.Error as e:
        print(f"[get_autorizacoes_by_card] ❌ Erro ao buscar autorizações: {e}")
        return []
    except Exception as e:
        print(f"[get_autorizacoes_by_card] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return []

def post_registrar_cpx(data, ip_origem, database_path=None):
    """
    Registra uma solicitação de autorização de exame no banco de dados.
    
    Args:
        data: Dicionário contendo os dados da autorização
        ip_origem: IP de origem da requisição
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        dict: {'success': True, 'id': id_inserido} ou {'success': False, 'error': mensagem}
    """
    from ..verifix import verificar_injection
    if verificar_injection([data, ip_origem]):
        return {'success': False, 'error': 'Entrada inválida detectada'}

    print("[post_registrar_cpx] Iniciando registro de autorização de exame")
    print(f"[post_registrar_cpx] Dados recebidos: id_app={data.get('id_app')}, card={data.get('card')}, nome={data.get('nome')}, exame={data.get('nomeExame')}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        # Extrair dados do dicionário
        id_app = data.get('id_app')
        card_beneficiario = data.get('card')
        nome_beneficiario = data.get('nome')
        nome_exame = data.get('nomeExame') or 'Não especificado'
        documento_path = data.get('documento_path', '')
        timestamp_solicitacao = data.get('timestamp')
        session_token = data.get('session_token', '')
        
        # Validar campos obrigatórios
        if not all([id_app, card_beneficiario, nome_beneficiario]):
            return {
                'success': False, 
                'error': 'Campos obrigatórios faltando: id_app, card, nome'
            }
        
        # Inserir no banco de dados
        cur.execute("""
            INSERT INTO autorizacoes_exames (
                id_app,
                card_beneficiario,
                nome_beneficiario,
                nome_exame,
                documento_path,
                timestamp_solicitacao,
                ip_origem,
                session_token,
                status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pendente')
        """, (
            id_app,
            card_beneficiario,
            nome_beneficiario,
            nome_exame,
            documento_path,
            timestamp_solicitacao,
            ip_origem,
            session_token
        ))
        
        conn.commit()
        id_inserido = cur.lastrowid
        
        print(f"[post_registrar_cpx] ✅ Autorização registrada com sucesso. ID: {id_inserido}")
        
        conn.close()
        
        return {
            'success': True,
            'id': id_inserido,
            'message': 'Autorização de exame registrada com sucesso'
        }
        
    except db.Error as e:
        print(f"[post_registrar_cpx] ❌ Erro ao registrar autorização: {e}")
        return {
            'success': False,
            'error': f'Erro ao registrar no banco de dados: {str(e)}'
        }
    except Exception as e:
        print(f"[post_registrar_cpx] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return {
            'success': False,
            'error': f'Erro inesperado: {str(e)}'
        }


def get_autorizacoes_pendentes_cpx(status_filtro=None, user_id=None, tipo_usuario=None, database_path=None):
    """
    Busca autorizações de alta complexidade, opcionalmente filtradas por status.
    Retorna apenas autorizações sem auditor responsável OU que sejam do próprio usuário.
    
    Args:
        status_filtro: Status específico para filtrar (opcional, se None retorna todas)
        user_id: ID do usuário logado (opcional) - NÃO USADO, mantido por compatibilidade
        tipo_usuario: Tipo do usuário logado (opcional, ex: 'agente', 'autorizacao', 'administrativo')
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        list: Lista de dicionários contendo as autorizações
    """
    from flask import session
    
    if status_filtro:
        print(f"[get_autorizacoes_pendentes_cpx] Buscando autorizações com status: {status_filtro}")
    else:
        print("[get_autorizacoes_pendentes_cpx] Buscando todas as autorizações")
    
    user_nome = session.get('user_nome')  # Pegar o nome do usuário da sessão
    
    if user_nome:
        print(f"[get_autorizacoes_pendentes_cpx] Filtrando para usuário: {user_nome}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        # Construir query base
        base_query = """
            SELECT 
                id,
                id_app,
                card_beneficiario,
                nome_beneficiario,
                nome_exame,
                documento_path,
                timestamp_solicitacao,
                ip_origem,
                session_token,
                status,
                data_hora_registro,
                motivo_rejeicao,
                audit_resp
            FROM autorizacoes_exames
        """
        
        where_clauses = []
        params = []
        
        # Filtro por status
        if status_filtro:
            where_clauses.append("status = ?")
            params.append(status_filtro)
        
        # Filtro por auditor responsável - PARA TODOS OS USUÁRIOS
        # Mostra apenas autorizações sem responsável OU que sejam do próprio usuário
        if user_nome:
            where_clauses.append("(audit_resp IS NULL OR audit_resp = ?)")
            params.append(user_nome)
        
        # Montar query final
        if where_clauses:
            query = base_query + " WHERE " + " AND ".join(where_clauses)
        else:
            query = base_query
        
        query += " ORDER BY data_hora_registro DESC"
        
        cur.execute(query, params)
        resultado = cur.fetchall()
        conn.close()
        
        # Converter db.Row para dicionários
        autorizacoes = []
        for row in resultado:
            autorizacoes.append({
                'id': row['id'],
                'id_app': row['id_app'],
                'card_beneficiario': row['card_beneficiario'],
                'nome_beneficiario': row['nome_beneficiario'],
                'nome_exame': row['nome_exame'],
                'documento_path': row['documento_path'],
                'timestamp_solicitacao': row['timestamp_solicitacao'],
                'ip_origem': row['ip_origem'],
                'session_token': row['session_token'],
                'status': row['status'],
                'created_at': row['data_hora_registro'],
                'motivo_rejeicao': row['motivo_rejeicao'],
                'audit_resp': row['audit_resp']
            })
        
        print(f"[get_autorizacoes_pendentes_cpx] Total de autorizações: {len(autorizacoes)}")
        return autorizacoes
        
    except db.Error as e:
        print(f"[get_autorizacoes_pendentes_cpx] ❌ Erro ao buscar autorizações: {e}")
        return []
    except Exception as e:
        print(f"[get_autorizacoes_pendentes_cpx] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return []


def get_autorizacao_cpx_by_id(autorizacao_id, database_path=None):
    """
    Busca uma autorização específica por ID.
    
    Args:
        autorizacao_id: ID da autorização
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        dict: Dicionário com os dados da autorização ou None
    """
    print(f"[get_autorizacao_cpx_by_id] Buscando autorização ID: {autorizacao_id}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        cur.execute("""
            SELECT 
                id,
                id_app,
                card_beneficiario,
                nome_beneficiario,
                nome_exame,
                documento_path,
                timestamp_solicitacao,
                ip_origem,
                session_token,
                status,
                data_hora_registro,
                motivo_rejeicao,
                audit_resp
            FROM autorizacoes_exames
            WHERE id = ?
        """, (autorizacao_id,))
        
        row = cur.fetchone()
        conn.close()
        
        if row:
            return {
                'id': row['id'],
                'id_app': row['id_app'],
                'card_beneficiario': row['card_beneficiario'],
                'nome_beneficiario': row['nome_beneficiario'],
                'nome_exame': row['nome_exame'],
                'documento_path': row['documento_path'],
                'timestamp_solicitacao': row['timestamp_solicitacao'],
                'ip_origem': row['ip_origem'],
                'session_token': row['session_token'],
                'status': row['status'],
                'created_at': row['data_hora_registro'],
                'motivo_rejeicao': row['motivo_rejeicao'],
                'audit_resp': row['audit_resp'],
                'audit_resp_nome': row['audit_resp'] or 'Não atribuído'
            }
        
        return None
        
    except db.Error as e:
        print(f"[get_autorizacao_cpx_by_id] ❌ Erro ao buscar autorização: {e}")
        return None
    except Exception as e:
        print(f"[get_autorizacao_cpx_by_id] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return None


def atualizar_status_autorizacao_cpx(autorizacao_id, novo_status, observacao=None, usuario_id=None, database_path=None):
    """
    Atualiza o status de uma autorização de alta complexidade.
    
    Args:
        autorizacao_id: ID da autorização
        novo_status: Novo status ('aprovado', 'rejeitado', 'pendente', 'em analise', 'cancelado')
        observacao: Observação sobre a decisão (opcional) - armazenado em motivo_rejeicao
        usuario_id: ID do usuário que processou (opcional) - não armazenado por falta de coluna
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        dict: {'success': True/False, 'message': mensagem}
    """
    print(f"[atualizar_status_autorizacao_cpx] ID: {autorizacao_id}, Status: {novo_status}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        # Verificar se a autorização existe
        cur.execute("SELECT id FROM autorizacoes_exames WHERE id = ?", (autorizacao_id,))
        if not cur.fetchone():
            conn.close()
            return {
                'success': False,
                'message': 'Autorização não encontrada'
            }
        
        # Atualizar o status e motivo_rejeicao (se fornecido)
        cur.execute("""
            UPDATE autorizacoes_exames
            SET status = ?,
                motivo_rejeicao = ?
            WHERE id = ?
        """, (novo_status, observacao, autorizacao_id))
        
        conn.commit()
        conn.close()
        
        print(f"[atualizar_status_autorizacao_cpx] ✅ Status atualizado com sucesso")
        
        return {
            'success': True,
            'message': f'Autorização {novo_status} com sucesso'
        }
        
    except db.Error as e:
        print(f"[atualizar_status_autorizacao_cpx] ❌ Erro ao atualizar: {e}")
        return {
            'success': False,
            'message': f'Erro ao atualizar status: {str(e)}'
        }
    except Exception as e:
        print(f"[atualizar_status_autorizacao_cpx] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return {
            'success': False,
            'message': f'Erro inesperado: {str(e)}'
        }


def atribuir_auditor_responsavel(autorizacao_id, usuario_nome, database_path=None):
    """
    Atribui um auditor responsável a uma autorização de alta complexidade.
    
    Args:
        autorizacao_id: ID da autorização
        usuario_nome: Nome do usuário que será responsável
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        dict: {'success': True/False, 'message': mensagem}
    """
    print(f"[atribuir_auditor_responsavel] ID Autorização: {autorizacao_id}, Usuário: {usuario_nome}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        # Verificar se a autorização existe
        cur.execute("SELECT id, audit_resp FROM autorizacoes_exames WHERE id = ?", (autorizacao_id,))
        result = cur.fetchone()
        
        if not result:
            conn.close()
            return {
                'success': False,
                'message': 'Autorização não encontrada'
            }
        
        # Verificar se já tem responsável
        if result['audit_resp'] and result['audit_resp'] != usuario_nome:
            conn.close()
            return {
                'success': False,
                'message': 'Esta autorização já possui um auditor responsável'
            }
        
        # Atribuir responsável e mudar status para 'em analise'
        cur.execute("""
            UPDATE autorizacoes_exames
            SET audit_resp = ?,
                status = 'em analise'
            WHERE id = ?
        """, (usuario_nome, autorizacao_id))
        
        conn.commit()
        conn.close()
        
        print(f"[atribuir_auditor_responsavel] ✅ Auditor atribuído e status alterado para 'em analise'")
        
        return {
            'success': True,
            'message': 'Você agora é responsável por esta autorização e ela está em análise'
        }
        
    except db.Error as e:
        print(f"[atribuir_auditor_responsavel] ❌ Erro ao atribuir auditor: {e}")
        return {
            'success': False,
            'message': f'Erro ao atribuir responsável: {str(e)}'
        }
    except Exception as e:
        print(f"[atribuir_auditor_responsavel] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()
        return {
            'success': False,
            'message': f'Erro inesperado: {str(e)}'
        }
    
def post_app_id(app_id, cpf, database_path=None):
    """
    Associa o app_id do aplicativo com o CPF do beneficiário na tabela de beneficiários.
    
    Args:
        app_id: ID do aplicativo (string)
        cpf: CPF do beneficiário (string)
        database_path: Caminho do banco de dados (opcional)
    
    Returns:
        bool: True se a associação foi feita com sucesso, False caso contrário
    """
    from ..verifix import verificar_injection
    if verificar_injection([app_id, cpf]):
        return False

    print(f"[post_app_id] Associando app_id: {app_id} com CPF: {cpf}")
    
    try:
        conn = get_db_connection(database_path)
        cur = conn.cursor()
        
        # Garantir que a coluna id_app exista (bancos legados podem nao ter)
        cur.execute("PRAGMA table_info(beneficiarios)")
        colunas = {row[1] for row in cur.fetchall()}
        if 'id_app' not in colunas:
            cur.execute("ALTER TABLE beneficiarios ADD COLUMN id_app TEXT")

        # Normalizar CPF (manter apenas digitos) para evitar falha por formato
        import re
        cpf_raw = (cpf or '').strip()
        cpf_digits = re.sub(r"\D", "", cpf_raw)

        # Verificar se o beneficiario existe
        if cpf_digits and cpf_digits != cpf_raw:
            cur.execute(
                """
                SELECT sCpfUSR
                FROM beneficiarios
                WHERE sCpfUSR = ? OR sCpfUSR = ?
                """,
                (cpf_raw, cpf_digits),
            )
        else:
            cur.execute(
                """
                SELECT sCpfUSR
                FROM beneficiarios
                WHERE sCpfUSR = ?
                """,
                (cpf_raw,),
            )
        result = cur.fetchone()
        
        if not result:
            print(f"[post_app_id] ❌ Beneficiário com CPF {cpf} não encontrado")
            conn.close()
            return False
        
        # Atualizar o app_id do beneficiário
        if cpf_digits and cpf_digits != cpf_raw:
            cur.execute(
                """
                UPDATE beneficiarios
                SET id_app = ?
                WHERE (sCpfUSR = ? OR sCpfUSR = ?)
                  AND sMotivoCancelamentoUSR IS NULL
                """,
                (app_id, cpf_raw, cpf_digits),
            )
        else:
            cur.execute(
                """
                UPDATE beneficiarios
                SET id_app = ?
                WHERE sCpfUSR = ?
                  AND sMotivoCancelamentoUSR IS NULL
                """,
                (app_id, cpf_raw),
            )

        if cur.rowcount == 0:
            print("[post_app_id] Nenhuma linha atualizada - CPF nao encontrado")
        
        conn.commit()
        conn.close()
        
        print(f"[post_app_id] ✅ app_id associado com sucesso ao beneficiário")
        return True
        
    except db.Error as e:
        print(f"[post_app_id] ❌ Erro ao associar app_id: {e}")
        return False
    except Exception as e:
        print(f"[post_app_id] ❌ Erro inesperado: {e}")
        import traceback
        traceback.print_exc()


def get_proposta_corretor(corretor_resp, tipo_contrato, database_path=None):
    """
    Retorna o último número de proposta do corretor (apenas propostas com número puramente numérico)
    e o próximo número sugerido.
    """
    conn = get_db_connection(database_path)
    cur = conn.cursor()
    try:
        cur.execute(
            """
            SELECT numero_proposta FROM venda
                        WHERE corretor_resp = ?
                            AND tipo_contrato = ?
              AND numero_proposta GLOB '[0-9]*'
            ORDER BY data_venda DESC
            LIMIT 1
            """,
                        (corretor_resp, tipo_contrato)
        )
        row = cur.fetchone()
        if row is None:
            return None
        ultimo = int(row[0])
        return {
            'corretor': corretor_resp,
                        'tipo_contrato': tipo_contrato,
            'ultimo_numero': str(ultimo),
            'proximo_numero': str(ultimo + 1)
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Usuários: ativo/inativo e tela de administração do suporte (/suporte)
# ---------------------------------------------------------------------------
# A coluna usuarios.ativo (1 = pode entrar, 0 = desativado) é criada na
# primeira vez que é usada, como as outras colunas novas da tabela
# (veja cadastrar_usuario). Todo usuário já existente fica ativo.
# Usuário desativado não entra no sistema e, se estiver logado, perde a
# sessão na requisição seguinte; ele continua aparecendo nas listas e
# relatórios para não perder o histórico.

_coluna_ativo_ok = False


def _colunas_usuarios(cur):
    cur.execute("PRAGMA table_info(usuarios)")
    return {row['name'] if hasattr(row, 'keys') else row[1] for row in cur.fetchall()}


def garantir_coluna_ativo(conn):
    """Cria usuarios.ativo (padrão 1) se o banco ainda não tiver a coluna."""
    global _coluna_ativo_ok
    if _coluna_ativo_ok:
        return
    cur = conn.cursor()
    if 'ativo' not in _colunas_usuarios(cur):
        try:
            cur.execute("ALTER TABLE usuarios ADD COLUMN ativo INTEGER NOT NULL DEFAULT 1")
            conn.commit()
            print("[usuarios] coluna 'ativo' criada; todos os usuários existentes ficam ativos")
        except db.Error:
            # outro processo pode ter criado a coluna ao mesmo tempo
            conn.rollback()
            if 'ativo' not in _colunas_usuarios(cur):
                raise
    else:
        conn.commit()  # encerra a transação aberta pela consulta das colunas
    _coluna_ativo_ok = True


def usuario_esta_ativo(usuario):
    """True quando a linha de usuarios não está desativada."""
    if usuario is None:
        return False
    try:
        valor = usuario['ativo']
    except (KeyError, IndexError):
        return True  # banco sem a coluna: ninguém foi desativado ainda
    return valor is None or int(valor) == 1


# ids desativados, relidos do banco a cada poucos segundos em cada processo,
# para derrubar a sessão de quem foi desativado sem consultar o banco a cada
# requisição
INATIVOS_TTL_SEGUNDOS = 5
_inativos_cache = {'ids': frozenset(), 'lido_em': None}


def ids_usuarios_inativos(database_path=None):
    import time
    agora = time.monotonic()
    lido_em = _inativos_cache['lido_em']
    if lido_em is not None and agora - lido_em < INATIVOS_TTL_SEGUNDOS:
        return _inativos_cache['ids']
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_ativo(conn)
        cur = conn.cursor()
        cur.execute("SELECT id FROM usuarios WHERE ativo = 0")
        ids = frozenset(row['id'] for row in cur.fetchall())
    finally:
        conn.close()
    _inativos_cache['ids'] = ids
    _inativos_cache['lido_em'] = agora
    return ids


def _sem_senha(usuario):
    dados = {k: usuario[k] for k in usuario.keys()}
    dados.pop('senha', None)
    return dados


def listar_usuarios_admin(busca=None, area=None, classe=None, status=None, database_path=None):
    """
    Usuários para a tela do suporte, sem a senha.
      busca  - parte do nome, e-mail/login ou CPF
      area   - tipo_usuario exato
      classe - classe_usuario exata
      status - 'ativos', 'inativos' ou vazio (todos)
    """
    where, args = [], []
    if busca:
        termo = f"%{busca}%"
        where.append("(nome LIKE ? OR email LIKE ? OR cpf LIKE ?)")
        args += [termo, termo, termo]
    if area:
        where.append("tipo_usuario = ?")
        args.append(area)
    if classe:
        where.append("classe_usuario = ?")
        args.append(classe)
    if status == 'ativos':
        where.append("ativo = 1")
    elif status == 'inativos':
        where.append("ativo = 0")

    sql = ("SELECT id, nome, email, cpf, tipo_usuario, classe_usuario, ativo FROM usuarios"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY ativo DESC, nome")
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_ativo(conn)
        cur = conn.cursor()
        cur.execute(sql, tuple(args))
        return [_sem_senha(row) for row in cur.fetchall()]
    finally:
        conn.close()


def resumo_usuarios_admin(database_path=None):
    """Totais e valores existentes de área e classe (para os filtros)."""
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_ativo(conn)
        cur = conn.cursor()
        cur.execute("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN ativo = 1 THEN 1 ELSE 0 END) AS ativos,
                   SUM(CASE WHEN ativo = 0 THEN 1 ELSE 0 END) AS inativos
              FROM usuarios
        """)
        row = cur.fetchone()
        totais = {
            'total': int(row['total'] or 0),
            'ativos': int(row['ativos'] or 0),
            'inativos': int(row['inativos'] or 0),
        }
        cur.execute("SELECT DISTINCT tipo_usuario FROM usuarios WHERE tipo_usuario IS NOT NULL ORDER BY tipo_usuario")
        areas = [r['tipo_usuario'] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT classe_usuario FROM usuarios WHERE classe_usuario IS NOT NULL ORDER BY classe_usuario")
        classes = [r['classe_usuario'] for r in cur.fetchall()]
        return totais, areas, classes
    finally:
        conn.close()


def get_usuario_admin(usuario_id, database_path=None):
    """Todos os dados de um usuário, menos a senha; None se não existir."""
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_ativo(conn)
        garantir_coluna_acessos_extras(conn)
        cur = conn.cursor()
        cur.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,))
        row = cur.fetchone()
        return _sem_senha(row) if row else None
    finally:
        conn.close()


def definir_usuario_ativo(usuario_id, ativo, database_path=None):
    """Ativa (True) ou desativa (False) um usuário. True se o usuário existe."""
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_ativo(conn)
        cur = conn.cursor()
        cur.execute("UPDATE usuarios SET ativo = ? WHERE id = ?", (1 if ativo else 0, usuario_id))
        alterados = cur.rowcount
        conn.commit()
    except db.Error:
        conn.rollback()
        raise
    finally:
        conn.close()
    # este processo passa a ver a mudança na hora; os outros, em poucos segundos
    _inativos_cache['lido_em'] = None
    return alterados > 0


# Acessos extras: telas liberadas para um usuário específico além das da
# área dele (tipo_usuario). Gravados em usuarios.acessos_extras como lista
# separada por vírgula, ex.: 'alta_complexidade'.
ACESSOS_EXTRAS = {
    'alta_complexidade': 'Exames de alta complexidade',
}
_coluna_acessos_extras_ok = False


def garantir_coluna_acessos_extras(conn):
    """Cria usuarios.acessos_extras (vazia) se o banco ainda não tiver a coluna."""
    global _coluna_acessos_extras_ok
    if _coluna_acessos_extras_ok:
        return
    cur = conn.cursor()
    if 'acessos_extras' not in _colunas_usuarios(cur):
        try:
            cur.execute("ALTER TABLE usuarios ADD COLUMN acessos_extras TEXT")
            conn.commit()
            print("[usuarios] coluna 'acessos_extras' criada")
        except db.Error:
            # outro processo pode ter criado a coluna ao mesmo tempo
            conn.rollback()
            if 'acessos_extras' not in _colunas_usuarios(cur):
                raise
    else:
        conn.commit()  # encerra a transação aberta pela consulta das colunas
    _coluna_acessos_extras_ok = True


def separar_acessos_extras(valor):
    """'a, b' -> ['a', 'b'] (só os acessos que o sistema conhece, sem repetir)."""
    vistos = []
    for parte in str(valor or '').split(','):
        parte = parte.strip()
        if parte in ACESSOS_EXTRAS and parte not in vistos:
            vistos.append(parte)
    return vistos


# usuários com cada acesso extra, relidos do banco a cada poucos segundos
# (mesma ideia de ids_usuarios_inativos): liberar ou tirar vale sem novo login
_acessos_extras_cache = {'por_acesso': {}, 'lido_em': None}


def ids_com_acesso_extra(acesso, database_path=None):
    import time
    agora = time.monotonic()
    lido_em = _acessos_extras_cache['lido_em']
    if lido_em is None or agora - lido_em >= INATIVOS_TTL_SEGUNDOS:
        conn = get_db_connection(database_path)
        try:
            garantir_coluna_acessos_extras(conn)
            cur = conn.cursor()
            cur.execute("SELECT id, acessos_extras FROM usuarios "
                        "WHERE acessos_extras IS NOT NULL AND acessos_extras <> ''")
            por_acesso = {}
            for row in cur.fetchall():
                for item in separar_acessos_extras(row['acessos_extras']):
                    por_acesso.setdefault(item, set()).add(row['id'])
        finally:
            conn.close()
        _acessos_extras_cache['por_acesso'] = {k: frozenset(v) for k, v in por_acesso.items()}
        _acessos_extras_cache['lido_em'] = agora
    return _acessos_extras_cache['por_acesso'].get(acesso, frozenset())


def definir_acesso_extra(usuario_id, acesso, liberar, database_path=None):
    """Liga (True) ou desliga (False) um acesso extra do usuário. True se o usuário existe."""
    if acesso not in ACESSOS_EXTRAS:
        raise ValueError(f'acesso extra desconhecido: {acesso}')
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_acessos_extras(conn)
        cur = conn.cursor()
        cur.execute("SELECT acessos_extras FROM usuarios WHERE id = ?", (usuario_id,))
        row = cur.fetchone()
        if not row:
            conn.commit()
            return False
        atuais = separar_acessos_extras(row['acessos_extras'])
        if liberar and acesso not in atuais:
            atuais.append(acesso)
        elif not liberar and acesso in atuais:
            atuais.remove(acesso)
        cur.execute("UPDATE usuarios SET acessos_extras = ? WHERE id = ?",
                    (','.join(atuais) or None, usuario_id))
        conn.commit()
    except db.Error:
        conn.rollback()
        raise
    finally:
        conn.close()
    _acessos_extras_cache['lido_em'] = None
    return True


def _so_digitos(valor):
    return ''.join(ch for ch in str(valor or '') if ch.isdigit())


def conflitos_novo_usuario(email, cpf, database_path=None):
    """
    Campos ('email', 'cpf') que já pertencem a outro usuário.
    E-mail sem diferença de maiúsculas/espaços; CPF só pelos dígitos, porque
    o banco tem CPFs gravados com e sem pontuação.
    """
    email_norm = (email or '').strip().lower()
    cpf_norm = _so_digitos(cpf)
    conn = get_db_connection(database_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT email, cpf FROM usuarios")
        conflitos = set()
        for row in cur.fetchall():
            if email_norm and (row['email'] or '').strip().lower() == email_norm:
                conflitos.add('email')
            if cpf_norm and _so_digitos(row['cpf']) == cpf_norm:
                conflitos.add('cpf')
        return conflitos
    finally:
        conn.close()


def criar_usuario_admin(nome, cpf, email, senha_hash, tipo_usuario, classe_usuario,
                        identificador_proposta_pf=None, identificador_proposta_pj=None,
                        database_path=None):
    """
    Cadastra um usuário pela tela do suporte (já ativo) e devolve o id dele.
    A senha chega já com hash (o mesmo do login, cripto.hash_senha).
    """
    conn = get_db_connection(database_path)
    try:
        garantir_coluna_ativo(conn)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO usuarios (
                nome, cpf, email, senha, tipo_usuario, classe_usuario,
                identificador_proposta_pf, identificador_proposta_pj, ativo
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (nome, cpf, email, senha_hash, tipo_usuario, classe_usuario,
             identificador_proposta_pf, identificador_proposta_pj),
        )
        conn.commit()
        cur.execute("SELECT id FROM usuarios WHERE email = ? AND cpf = ? ORDER BY id DESC LIMIT 1",
                    (email, cpf))
        row = cur.fetchone()
        return row['id'] if row else None
    except db.Error:
        conn.rollback()
        raise
    finally:
        conn.close()
