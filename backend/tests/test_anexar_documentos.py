"""Upload de documentos da proposta (cad.adicionar_doc) em modo API.

    docker-compose run --rm backend python -m unittest discover -s tests
"""
import io
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

os.environ.setdefault('SECRET_KEY', 'teste')

from app import create_app  # noqa: E402

PROPOSTA = '9800100'
TELA_UPLOAD = f'/cad/render_doc_get?proposta={PROPOSTA}'


class AnexarDocumentos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)  # a rota grava em <cwd>/static/Documento_propostas
        self.patches = [
            mock.patch('app.models.database.ids_usuarios_inativos', return_value=frozenset()),
            mock.patch('app.routes.cadastro.atualizar_status_documentos_proposta'),
        ]
        for p in self.patches:
            p.start()
        self.app = create_app()
        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s.update(user_id=1, user_nome='Teste', tipo_usuario='vendas', classe_usuario='vendedor')

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def enviar(self, *arquivos):
        data = {'arquivos': [(io.BytesIO(conteudo), nome) for nome, conteudo in arquivos]}
        resp = self.client.post(f'/api/cad/adicionar_doc?proposta={PROPOSTA}', data=data,
                                content_type='multipart/form-data')
        return json.loads(resp.get_data(as_text=True))

    def membros_zip(self):
        pasta = os.path.join(self.tmp.name, 'static', 'Documento_propostas', PROPOSTA)
        zips = [f for f in os.listdir(pasta) if f.endswith('.zip')]
        with zipfile.ZipFile(os.path.join(pasta, zips[0])) as z:
            return z.namelist()

    def test_pdf_e_fotos_sao_aceitos(self):
        body = self.enviar(('rg.pdf', b'%PDF-1.4'), ('rg frente.JPG', b'\xff\xd8'), ('cpf.png', b'\x89PNG'))
        self.assertEqual(body['type'], 'redirect')
        self.assertIn('/documentos_contrato/9800100/listar', body['location'])
        self.assertEqual(len(self.membros_zip()), 3)

    def test_tipo_recusado_volta_para_tela_de_upload(self):
        # antes ia para a GET de adicionar_doc, que manda para a lista de contratos
        body = self.enviar(('contrato.docx', b'PK'))
        self.assertEqual(body['type'], 'redirect')
        self.assertTrue(body['location'].endswith(TELA_UPLOAD), body['location'])
        with self.client.session_transaction() as s:
            msgs = [m for _, m in s.get('_flashes', [])]
        self.assertTrue(any('contrato.docx' in m for m in msgs), msgs)

    def test_nome_so_com_caracteres_especiais_nao_quebra(self):
        body = self.enviar(('文件.pdf', b'%PDF-1.4'))
        self.assertEqual(body['type'], 'redirect')
        self.assertIn('/listar', body['location'])
        self.assertEqual(len(self.membros_zip()), 1)


if __name__ == '__main__':
    unittest.main()
