// cadastro/adicionar_documento.html
import { useState } from 'react'
import ApiForm from '../../components/ApiForm.jsx'
import AppLink from '../../components/AppLink.jsx'
import WindowLayout from '../../layouts/WindowLayout.jsx'
import { useTemplateContext } from '../../lib/page.jsx'
import { urlFor } from '../../lib/urlFor.js'

// mesmos tipos e limite do back (utils.DOCUMENTO_EXTENSOES e MAX_CONTENT_LENGTH)
const EXTENSOES = ['pdf', 'jpg', 'jpeg', 'png', 'zip', 'rar']
const LIMITE_MB = 30

function extensao(nome) {
  const i = nome.lastIndexOf('.')
  return i === -1 ? '' : nome.slice(i + 1).toLowerCase()
}

export default function AdicionarDocumento() {
  const ctx = useTemplateContext()
  const [erro, setErro] = useState(null)
  const [enviando, setEnviando] = useState(false)

  function validar(event) {
    const arquivos = Array.from(event.currentTarget.elements.arquivos?.files ?? [])
    const recusados = arquivos.filter((a) => !EXTENSOES.includes(extensao(a.name)))
    const total = arquivos.reduce((soma, a) => soma + a.size, 0)
    let mensagem = null
    if (recusados.length) {
      mensagem = `Tipo de arquivo não permitido: ${recusados.map((a) => a.name).join(', ')}. Envie PDF, JPG, PNG, ZIP ou RAR.`
    } else if (total > LIMITE_MB * 1024 * 1024) {
      mensagem = `Os arquivos somam ${(total / 1024 / 1024).toFixed(1)} MB; o limite por envio é ${LIMITE_MB} MB. Envie em partes.`
    }
    setErro(mensagem)
    if (mensagem) event.preventDefault()
    else setEnviando(true)
  }

  return (
    <WindowLayout>
      <h1>Anexar documentos da proposta</h1>
      <ApiForm
        action={urlFor('cad.adicionar_doc', { proposta: ctx.proposta })}
        method="POST"
        encType="multipart/form-data"
        onSubmit={validar}
        onResult={() => setEnviando(false)}
      >
        <div className="form-group">
          <label htmlFor="arquivos">Selecione os documentos para upload:</label>
          <input
            type="file"
            name="arquivos"
            id="arquivos"
            multiple
            required
            accept={EXTENSOES.map((e) => `.${e}`).join(',')}
            onChange={() => setErro(null)}
          />
          <small>PDF, JPG, PNG, ZIP ou RAR — até {LIMITE_MB} MB por envio.</small>
        </div>
        {erro && <p className="error" role="alert" style={{ color: '#b91c1c' }}>{erro}</p>}
        <button type="submit" className="btn" disabled={enviando}>
          <i className="fa-solid fa-upload" aria-hidden="true" /> {enviando ? 'Enviando…' : 'Enviar'}
        </button>
      </ApiForm>
      <p style={{ marginTop: '16px' }}>
        <AppLink href={urlFor('cad.listar_documentos_contrato', { proposta: ctx.proposta })}>
          <i className="fa-solid fa-folder-open" aria-hidden="true" /> Visualizar arquivos enviados desta proposta
        </AppLink>
      </p>
    </WindowLayout>
  )
}
