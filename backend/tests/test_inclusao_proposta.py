"""Número de proposta das inclusões: um contrato pode receber várias inclusões.

    docker-compose run --rm backend python -m unittest discover -s tests
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('SECRET_KEY', 'teste')

from app.models import database  # noqa: E402


class NumeroPropostaInclusao(unittest.TestCase):
    """Usa um SQLite no lugar do Postgres: só a numeração está em teste."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.banco = os.path.join(self.tmp.name, 'teste.db')
        conn = sqlite3.connect(self.banco)
        conn.execute("CREATE TABLE venda (id INTEGER PRIMARY KEY, numero_proposta TEXT UNIQUE)")
        conn.commit()
        conn.close()
        patch = mock.patch.object(database, 'get_db_connection',
                                  side_effect=lambda *_: sqlite3.connect(self.banco))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def _gravar(self, *numeros):
        conn = sqlite3.connect(self.banco)
        conn.executemany("INSERT INTO venda (numero_proposta) VALUES (?)", [(n,) for n in numeros])
        conn.commit()
        conn.close()

    def test_primeira_inclusao_usa_o_numero_do_contrato(self):
        self._gravar('6000025')
        self.assertEqual(database.numero_proposta_inclusao('A021091'), 'A021091')

    def test_segunda_inclusao_ganha_sufixo(self):
        self._gravar('6000025', 'A021091')
        self.assertEqual(database.numero_proposta_inclusao('A021091'), 'A021091-2')

    def test_continua_depois_do_maior_sufixo(self):
        self._gravar('A021091', 'A021091-2', 'A021091-3', 'A0210910')
        self.assertEqual(database.numero_proposta_inclusao(' A021091 '), 'A021091-4')

    def test_outro_contrato_com_mesmo_prefixo_nao_conta(self):
        self._gravar('A0210910', 'A021091X-5')
        self.assertEqual(database.numero_proposta_inclusao('A021091'), 'A021091')


if __name__ == '__main__':
    unittest.main()
