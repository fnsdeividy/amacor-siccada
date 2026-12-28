"""
Consulta de beneficiário para o site do plano (amacor-site), que preenche o
formulário do balcão pela carteirinha. Rotas em app/routes/integracao.py.
"""
import re

from .sac import conectar


def _texto(valor):
    """Texto sem espaços; o CSV de beneficiários grava célula vazia como NaN."""
    texto = str(valor if valor is not None else '').strip()
    return '' if texto.lower() == 'nan' else texto


def _formatos_cpf(cpf):
    """O CPF como veio, só com dígitos e com máscara: há dos três no banco."""
    digitos = re.sub(r'\D', '', cpf)
    if len(digitos) != 11:
        return []
    mascara = f'{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}'
    return [cpf, digitos, mascara]


def _email_por_cpf(conn, cpf):
    """E-mail da proposta mais recente em que a pessoa é titular."""
    formatos = _formatos_cpf(cpf)
    if not formatos:
        return ''
    r = conn.execute("""SELECT email FROM titulares
                        WHERE cpf IN (?, ?, ?) AND TRIM(COALESCE(email, '')) <> ''
                        ORDER BY id DESC LIMIT 1""", formatos).fetchone()
    return _texto(r['email']) if r else ''


def dados_beneficiario(carteirinha):
    """Dados de contato do beneficiário, ou None se a carteirinha não existe.

    `beneficiarios` não tem e-mail: ele vem da venda (`titulares`), pelo CPF do
    beneficiário. Sem ele, usa o do responsável pelo contrato e avisa em
    `email_do_responsavel`, porque a mensagem vai para outra pessoa.
    """
    codigo = _texto(carteirinha)
    if not codigo:
        return None
    conn = conectar()
    try:
        r = conn.execute("""SELECT sCodigoUSR, sNomeUSR, sCpfUSR, sCpfCgcResp, sNomePRD,
                                   dExclusaoUSR, fone_tit, fone_cnt
                            FROM beneficiarios WHERE sCodigoUSR = ?""", (codigo,)).fetchone()
        if not r:
            return None
        cpf = _texto(r['sCpfUSR'])
        email = _email_por_cpf(conn, cpf)
        do_responsavel = False
        if not email:
            email = _email_por_cpf(conn, _texto(r['sCpfCgcResp']))
            do_responsavel = bool(email)
        return {
            'carteirinha': _texto(r['sCodigoUSR']),
            'nome': _texto(r['sNomeUSR']),
            'cpf': cpf,
            'plano': _texto(r['sNomePRD']),
            'telefone': _texto(r['fone_tit']) or _texto(r['fone_cnt']),
            'email': email,
            'email_do_responsavel': do_responsavel,
            'ativo': not _texto(r['dExclusaoUSR']),
        }
    finally:
        conn.close()
