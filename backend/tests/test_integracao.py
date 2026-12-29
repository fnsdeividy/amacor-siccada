"""Consulta de beneficiário pelo site do plano.

    docker-compose run --rm backend python -m unittest discover -s tests
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('SECRET_KEY', 'teste')

from app import create_app  # noqa: E402
from app.models import integracao  # noqa: E402

URL = '/api/integracao/beneficiario'


class ConsultaBeneficiario(unittest.TestCase):
    """Usa um SQLite no lugar do Postgres."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.banco = os.path.join(self.tmp.name, 'teste.db')
        conn = self._conectar()
        conn.executescript("""
            CREATE TABLE beneficiarios (sCodigoUSR TEXT, sNomeUSR TEXT, sCpfUSR TEXT, sCpfCgcResp TEXT,
                sNomePRD TEXT, dExclusaoUSR TEXT, fone_tit TEXT, Fone_CNT TEXT);
            CREATE TABLE titulares (id INTEGER PRIMARY KEY, cpf TEXT, email TEXT);
            INSERT INTO beneficiarios VALUES
                ('001.000001-00', ' MARIA TESTE ', '11122233344', '11122233344', 'EXCLUSIVO I', NULL, 'NaN', '21999990000'),
                ('001.000001-01', 'FILHO TESTE', '55566677788', '11122233344', 'EXCLUSIVO I', NULL, '21988880000', NULL),
                ('001.000002-00', 'EX CLIENTE', NULL, NULL, 'NaN', '01/02/2025', NULL, NULL);
            INSERT INTO titulares (cpf, email) VALUES
                ('111.222.333-44', 'antigo@exemplo.com'), ('11122233344', ' maria@exemplo.com '), ('11122233344', ' ');
        """)
        conn.close()
        for p in (mock.patch.object(integracao, 'conectar', side_effect=self._conectar),
                  mock.patch.dict(os.environ, {'INTEGRACAO_SITE_TOKEN': 'token-teste'})):
            p.start()
            self.addCleanup(p.stop)
        self.client = create_app().test_client()

    def _conectar(self):
        conn = sqlite3.connect(self.banco)
        conn.row_factory = sqlite3.Row
        return conn

    def consultar(self, carteirinha, token='token-teste'):
        return self.client.post(URL, json={'carteirinha': carteirinha}, headers={'X-Integracao-Token': token})

    def test_devolve_os_dados_e_o_email_mais_recente(self):
        resp = self.consultar(' 001.000001-00 ')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {
            'encontrado': True, 'carteirinha': '001.000001-00', 'nome': 'MARIA TESTE', 'cpf': '11122233344',
            'plano': 'EXCLUSIVO I', 'telefone': '21999990000', 'email': 'maria@exemplo.com',
            'email_do_responsavel': False, 'ativo': True})

    def test_dependente_recebe_o_email_do_responsavel_com_aviso(self):
        dados = self.consultar('001.000001-01').get_json()
        self.assertEqual(dados['email'], 'maria@exemplo.com')
        self.assertTrue(dados['email_do_responsavel'])
        self.assertEqual(dados['telefone'], '21988880000')

    def test_excluido_e_sem_dados(self):
        dados = self.consultar('001.000002-00').get_json()
        self.assertFalse(dados['ativo'])
        self.assertEqual((dados['cpf'], dados['plano'], dados['telefone'], dados['email']), ('', '', '', ''))
        self.assertFalse(dados['email_do_responsavel'])

    def test_carteirinha_inexistente(self):
        self.assertEqual(self.consultar('999.999999-99').get_json(), {'encontrado': False})

    def test_corpo_invalido(self):
        for corpo in ({}, {'carteirinha': ' '}, {'carteirinha': 1}, ['x']):
            resp = self.client.post(URL, json=corpo, headers={'X-Integracao-Token': 'token-teste'})
            self.assertEqual(resp.status_code, 400, corpo)

    def test_token_errado_ou_ausente(self):
        self.assertEqual(self.consultar('001.000001-00', token='outro').status_code, 401)
        self.assertEqual(self.client.post(URL, json={'carteirinha': '001.000001-00'}).status_code, 401)

    def test_sem_token_configurado_fica_desligada(self):
        with mock.patch.dict(os.environ, {'INTEGRACAO_SITE_TOKEN': ''}):
            self.assertEqual(self.consultar('001.000001-00', token='').status_code, 503)


if __name__ == '__main__':
    unittest.main()
