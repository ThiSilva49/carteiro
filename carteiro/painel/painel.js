const $ = (id) => document.getElementById(id)

const SITUACOES = { pendente: 'Na fila', entregue: 'Entregue', falhou: 'Falhou' }
const CARIMBOS = { pendente: 'NA FILA', entregue: 'ENTREGUE', falhou: 'FALHOU' }

let chave = sessionStorage.getItem('carteiro:chave') ?? ''
let filtro = ''
let escolhida = null
let timer

/** Cria um elemento. O texto entra sempre como texto, nunca como HTML. */
function el(tag, props = {}, ...filhos) {
  const { atributos = {}, ...resto } = props
  const no = Object.assign(document.createElement(tag), resto)
  for (const [nome, valor] of Object.entries(atributos)) no.setAttribute(nome, valor)
  no.append(...filhos.filter((f) => f !== null))
  return no
}

class ChaveRecusada extends Error {}

async function chamar(caminho, metodo = 'GET', corpo) {
  const resposta = await fetch(`api/${caminho}`, {
    method: metodo,
    headers: { Authorization: `Bearer ${chave}`, 'Content-Type': 'application/json' },
    body: corpo && JSON.stringify(corpo),
  }).catch(() => {
    throw new Error('O Carteiro não respondeu. Confira se ele está rodando.')
  })
  if (resposta.status === 401) throw new ChaveRecusada('Esta chave não confere.')
  const dados = await resposta.json().catch(() => ({}))
  if (!resposta.ok) {
    const detalhe = Array.isArray(dados.detail)
      ? dados.detail.map((d) => d.msg.replace('Value error, ', '')).join('. ')
      : dados.detail
    throw new Error(detalhe ?? `O Carteiro respondeu com erro ${resposta.status}.`)
  }
  return dados
}

const horario = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'medium' })
const quando = (iso) => horario.format(new Date(iso))

function daquiA(iso) {
  const s = Math.round((new Date(iso) - Date.now()) / 1000)
  if (s <= 0) return 'agora'
  if (s < 60) return `em ${s} s`
  if (s < 3600) return `em ${Math.round(s / 60)} min`
  return `em ${Math.round(s / 3600)} h`
}

const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`

/** Só troca o conteúdo se mudou, para não tirar o foco de quem usa o teclado. */
function trocar(alvo, assinatura, montar) {
  const texto = JSON.stringify(assinatura)
  if (alvo.dataset.versao === texto) return
  const foco = alvo.contains(document.activeElement) ? document.activeElement.dataset.id : null
  alvo.dataset.versao = texto
  alvo.replaceChildren(...montar())
  if (foco) alvo.querySelector(`[data-id="${CSS.escape(foco)}"]`)?.focus()
}

function mostrarFiltros(resumo) {
  const opcoes = [
    ['', 'Todas', resumo.pendentes + resumo.entregues + resumo.falhas],
    ['pendente', 'Na fila', resumo.pendentes],
    ['entregue', 'Entregues', resumo.entregues],
    ['falhou', 'Falharam', resumo.falhas],
  ]
  trocar($('filtros'), [opcoes, filtro], () =>
    opcoes.map(([valor, nome, total]) => {
      const botao = el('button', {
        type: 'button',
        textContent: `${nome} ${total}`,
        atributos: { 'aria-pressed': filtro === valor, 'data-id': `filtro-${valor}` },
      })
      botao.onclick = () => {
        filtro = valor
        atualizar()
      }
      return botao
    }),
  )
  $('de-primeira').textContent = resumo.entregues
    ? `Últimas 24 horas. ${resumo.de_primeira} de ${resumo.entregues} chegaram na primeira tentativa.`
    : 'Últimas 24 horas.'
  $('demo').hidden = !resumo.demo
}

function descreverSituacao(e) {
  if (e.situacao === 'pendente' && e.tentativas > 0) return `Tenta de novo ${daquiA(e.proxima_em)}`
  if (e.situacao === 'falhou') return e.ultimo_problema
  return e.tentativas ? plural(e.tentativas, 'tentativa', 'tentativas') : 'Aguardando envio'
}

function mostrarEntregas(entregas) {
  const linhas = entregas.map((e) => ({ ...e, detalhe: descreverSituacao(e) }))
  trocar($('entregas'), [linhas, escolhida], () => {
    if (!linhas.length) {
      const texto = filtro
        ? 'Nenhuma entrega nesta situação.'
        : 'Nenhuma entrega ainda. Cadastre um destino e publique um evento em POST /api/eventos.'
      return [el('li', { className: 'vazio ajuda', textContent: texto })]
    }
    return linhas.map((e) => {
      const botao = el(
        'button',
        { type: 'button', className: 'item', atributos: { 'aria-current': e.id === escolhida, 'data-id': e.id } },
        el('span', {}, el('strong', { textContent: e.tipo }), el('small', { textContent: e.destino })),
        el(
          'span',
          { className: `situacao ${e.situacao}` },
          SITUACOES[e.situacao],
          el('small', { textContent: e.detalhe }),
        ),
      )
      botao.onclick = async () => {
        escolhida = e.id
        await atualizar()
        if (matchMedia('(max-width: 58rem)').matches) $('detalhe').scrollIntoView({ block: 'start' })
      }
      return el('li', {}, botao)
    })
  })
}

function carimbo(situacao, data) {
  const [dia, hora] = quando(data).split(', ')
  const molde = document.createElement('template')
  // Só textos fixos e datas formatadas aqui entram neste SVG.
  molde.innerHTML = `
    <svg class="carimbo ${situacao}" viewBox="0 0 120 120" role="img" aria-label="${SITUACOES[situacao]}">
      <circle cx="60" cy="60" r="55" stroke-width="3"/>
      <circle cx="60" cy="60" r="49" stroke-width="1"/>
      <path d="M12 47h96M12 74h96" stroke-width="1.5"/>
      <text x="60" y="37" font-size="11">${dia}</text>
      <text x="60" y="66" font-size="16" textLength="80" lengthAdjust="spacingAndGlyphs">${CARIMBOS[situacao]}</text>
      <text x="60" y="89" font-size="11">${hora}</text>
    </svg>`
  return molde.content.firstElementChild
}

function passo(classe, titulo, ...detalhes) {
  return el(
    'li',
    { className: classe },
    el('strong', { textContent: titulo }),
    ...detalhes.filter(Boolean).map((texto) => el('small', { textContent: texto })),
  )
}

function mostrarDetalhe(e) {
  if (!e) {
    trocar($('detalhe'), null, () => [
      el('p', { className: 'ajuda', textContent: 'Escolha uma entrega para ver o rastreio dela.' }),
    ])
    return
  }
  const proxima = e.situacao === 'pendente' ? daquiA(e.proxima_em) : null
  trocar($('detalhe'), [e, proxima], () => {
    const passos = e.historico.map((t) => {
      const ok = t.status_http >= 200 && t.status_http < 300
      return passo(
        ok ? 'entregue' : 'falhou',
        `Tentativa ${t.numero}: ${t.erro ?? `HTTP ${t.status_http}`}`,
        `${quando(t.feita_em)}, levou ${t.duracao_ms} ms`,
        !ok && t.resposta ? `Resposta: ${t.resposta}` : null,
      )
    })
    if (proxima) passos.push(passo('pendente futuro', `Próxima tentativa ${proxima}`))

    let reenviar = null
    if (e.situacao === 'falhou') {
      reenviar = el('button', { type: 'button', textContent: 'Reenviar', atributos: { 'data-id': 'reenviar' } })
      reenviar.onclick = () => executar(reenviar, () => chamar(`entregas/${e.id}/reenviar`, 'POST'))
    }
    const aberto = $('detalhe').querySelector('details')?.open ?? false
    return [
      el(
        'div',
        { className: 'endereco' },
        el(
          'div',
          {},
          el('h2', { textContent: e.tipo }),
          el('p', { textContent: `Para ${e.destino}` }),
          el('p', { className: 'ajuda', textContent: e.url }),
        ),
        carimbo(e.situacao, e.concluida_em ?? e.criado_em),
      ),
      el('ol', { className: 'rastreio' }, passo('', 'Evento recebido', quando(e.criado_em)), ...passos),
      reenviar,
      el(
        'details',
        { open: aberto },
        el('summary', { textContent: 'Dados enviados' }),
        el('pre', { textContent: JSON.stringify(e.dados, null, 2) }),
      ),
    ].filter(Boolean)
  })
}

function mostrarDestinos(destinos) {
  trocar($('destinos'), destinos, () => {
    if (!destinos.length) {
      return [el('li', { className: 'vazio ajuda', textContent: 'Nenhum destino cadastrado.' })]
    }
    return destinos.map((d) => {
      const acao = d.ativo ? 'Pausar' : 'Reativar'
      const botao = el('button', {
        type: 'button',
        className: 'texto',
        textContent: acao,
        atributos: { 'aria-label': `${acao} ${d.nome}`, 'data-id': d.id },
      })
      botao.onclick = () =>
        executar(botao, () => chamar(`destinos/${d.id}`, 'PATCH', { ativo: !d.ativo }))
      const segredo = el('button', {
        type: 'button',
        className: 'texto',
        textContent: 'Trocar segredo',
        atributos: { 'aria-label': `Trocar segredo de ${d.nome}`, 'data-id': `segredo-${d.id}` },
      })
      segredo.onclick = () =>
        executar(segredo, async () =>
          mostrarSegredo(await chamar(`destinos/${d.id}/segredo`, 'POST'), true),
        )
      let reenviar = null
      if (d.falhas) {
        reenviar = el('button', {
          type: 'button',
          className: 'texto',
          textContent: `Reenviar ${plural(d.falhas, 'falha', 'falhas')}`,
          atributos: { 'data-id': `reenviar-${d.id}` },
        })
        reenviar.onclick = () =>
          executar(reenviar, () => chamar(`destinos/${d.id}/reenviar`, 'POST'))
      }
      const tipos = d.tipos.length ? d.tipos.join(', ') : 'todos os eventos'
      return el(
        'li',
        { className: 'item' },
        el(
          'span',
          {},
          el('strong', { textContent: d.nome }),
          d.ativo ? null : ' (pausado, as entregas esperam na fila)',
          el('small', { textContent: `${d.url}, recebe ${tipos}` }),
        ),
        el('span', { className: 'acoes' }, reenviar, segredo, botao),
      )
    })
  })
}

function mostrarSegredo(destino, troca) {
  $('segredo-nome').textContent = destino.nome
  $('segredo-valor').textContent = destino.segredo
  $('segredo-troca').hidden = !troca
  $('segredo').hidden = false
  $('segredo').scrollIntoView({ block: 'nearest' })
}

async function atualizar() {
  clearTimeout(timer)
  try {
    const [resumo, entregas, destinos] = await Promise.all([
      chamar('resumo'),
      chamar(`entregas${filtro ? `?situacao=${filtro}` : ''}`),
      chamar('destinos'),
    ])
    escolhida ??= entregas[0]?.id ?? null
    const detalhe = escolhida ? await chamar(`entregas/${escolhida}`) : null

    $('entrada').hidden = true
    $('painel').hidden = $('sair').hidden = false
    $('erro-painel').textContent = ''
    mostrarFiltros(resumo)
    mostrarEntregas(entregas)
    mostrarDetalhe(detalhe)
    mostrarDestinos(destinos)
  } catch (erro) {
    if (erro instanceof ChaveRecusada) return pedirChave(erro.message)
    $('erro-painel').textContent = erro.message
    $('erro-chave').textContent = erro.message
  }
  clearTimeout(timer)
  timer = setTimeout(atualizar, 2000)
}

async function executar(botao, acao) {
  botao.disabled = true
  try {
    await acao()
    await atualizar()
  } catch (erro) {
    $('erro-painel').textContent = erro.message
  } finally {
    botao.disabled = false
  }
}

function pedirChave(mensagem) {
  clearTimeout(timer)
  chave = ''
  sessionStorage.removeItem('carteiro:chave')
  $('painel').hidden = $('sair').hidden = true
  $('entrada').hidden = false
  $('erro-chave').textContent = mensagem
  $('chave').focus()
}

$('form-chave').onsubmit = (evento) => {
  evento.preventDefault()
  chave = $('chave').value
  sessionStorage.setItem('carteiro:chave', chave)
  $('chave').value = ''
  atualizar()
}

$('sair').onclick = () => {
  escolhida = null
  $('segredo').hidden = true
  pedirChave('')
}

$('demo').onclick = () =>
  executar($('demo'), async () => {
    await chamar('demo', 'POST')
    filtro = ''
    escolhida = null
  })

$('form-destino').onsubmit = async (evento) => {
  evento.preventDefault()
  const form = evento.target
  const { nome, url, tipos } = Object.fromEntries(new FormData(form))
  $('erro-destino').textContent = ''
  try {
    const criado = await chamar('destinos', 'POST', {
      nome,
      url,
      tipos: tipos.split(/[\s,]+/).filter(Boolean),
    })
    form.reset()
    mostrarSegredo(criado, false)
    await atualizar()
  } catch (erro) {
    $('erro-destino').textContent = erro.message
  }
}

if (chave) atualizar()
else pedirChave('')
