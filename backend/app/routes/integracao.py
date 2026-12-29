"""
Rotas chamadas por outros sistemas da Amacor, de servidor para servidor.

Não usam a sessão de usuário: quem chama se identifica com o token de
INTEGRACAO_SITE_TOKEN no cabeçalho X-Integracao-Token. Sem a variável definida,
a integração fica desligada.
"""
import hmac
import os

from flask import Blueprint, jsonify, request

from .. import db
from ..models import integracao

integracao_bp = Blueprint('integracao', __name__)


@integracao_bp.before_request
def _autenticar():
    esperado = os.environ.get('INTEGRACAO_SITE_TOKEN', '')
    if not esperado:
        return jsonify({'erro': 'Integração não configurada'}), 503
    recebido = request.headers.get('X-Integracao-Token', '')
    if not hmac.compare_digest(recebido.encode(), esperado.encode()):
        return jsonify({'erro': 'Não autorizado'}), 401
    return None


@integracao_bp.route('/beneficiario', methods=['POST'])
def beneficiario():
    """Dados do beneficiário pela carteirinha. É POST para a carteirinha não
    ficar gravada na URL dos logs de acesso."""
    dados = request.get_json(silent=True)
    carteirinha = dados.get('carteirinha') if isinstance(dados, dict) else None
    if not isinstance(carteirinha, str) or not carteirinha.strip():
        return jsonify({'erro': 'Informe a carteirinha'}), 400
    try:
        encontrado = integracao.dados_beneficiario(carteirinha)
    except db.Error as e:
        print(f'[integracao] erro ao consultar beneficiário: {type(e).__name__}')
        return jsonify({'erro': 'Banco de dados indisponível'}), 503
    if not encontrado:
        return jsonify({'encontrado': False})
    return jsonify({'encontrado': True, **encontrado})
