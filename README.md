# Carteiro

[![CI](https://github.com/ThiSilva49/carteiro/actions/workflows/ci.yml/badge.svg)](https://github.com/ThiSilva49/carteiro/actions/workflows/ci.yml)

Serviço que entrega **webhooks** de forma confiável. Seu sistema publica um evento uma vez, e o Carteiro cuida de levar a cada destino: põe na fila, assina, tenta de novo quando o outro lado cai e mostra o rastreio de cada entrega.

![Painel com a lista de entregas e, ao lado, o rastreio de uma que chegou na terceira tentativa](docs/painel.png)

## O problema

Avisar outro sistema parece ser só um `POST`. Mas e se ele estiver fora do ar? E se o seu processo cair no meio do envio? E se a resposta se perder e você não souber se chegou? O Carteiro trata esses casos.

## O que ele faz

- **Novas tentativas com espera crescente**: 10 s, 30 s, 90 s e assim por diante, por cerca de 3 horas (8 tentativas).
- **Assinatura HMAC** no formato [Standard Webhooks](https://www.standardwebhooks.com), para o destino conferir a origem.
- **Idempotência**: publicar duas vezes com a mesma `Idempotency-Key` cria um evento só.
- **Reenvio em lote**: quando um destino volta de uma queda, um clique reenvia tudo o que falhou nele.
- **Troca de segredo sem parar**: por 24 horas as entregas saem assinadas com o novo e com o anterior.
- **Limpeza automática** dos eventos concluídos há mais de 30 dias.
- **Filtro por tipo** e pausa de destino.
- **Painel** com o histórico de cada tentativa: resposta, erro e duração.
- **Proteção contra SSRF**: não envia para endereços da rede interna.

## Como rodar

Com Docker:

```bash
docker compose up --build
```

Abra <http://localhost:8000>, entre com a chave `chave-local` e clique em **Enviar eventos de exemplo**. A demonstração tem um destino que sempre responde, um que falha duas vezes e volta, e um fora do ar. A documentação interativa da API fica em `/docs`.

Publicando um evento:

```bash
curl -X POST http://localhost:8000/api/eventos \
  -H "Authorization: Bearer chave-local" \
  -H "Idempotency-Key: pedido-1042-pago" \
  -H "Content-Type: application/json" \
  -d '{"tipo": "pedido.pago", "dados": {"pedido": 1042}}'
```

## Como funciona

```
POST /api/eventos ──► uma transação: evento + uma entrega por destino
                                         │
                       PostgreSQL (tabela entregas = fila)
                                         │  for update skip locked
                        ┌────────────────┼────────────────┐
                   instância 1      instância 2      instância 3
                        └────────────────┼────────────────┘
                                         ▼
                 2xx: entregue · 410: falhou · resto: volta para a fila
```

### Por que a fila fica no PostgreSQL

O evento e as entregas são gravados na mesma transação: ou ficam os dois, ou nenhum. Com uma fila separada, o processo poderia cair entre gravar no banco e publicar na fila, e o evento se perderia. O custo é um limite de vazão menor que o de um RabbitMQ ou Kafka.

### Várias instâncias sem disputa

`for update skip locked` faz cada instância pular as linhas que outra já pegou, em vez de esperar. Um teste coloca seis disputando 60 entregas e confere que nenhuma se repete.

### Se o processo cair no meio do envio

Reservar uma entrega é empurrar a próxima tentativa 60 segundos para a frente. Se o processo morrer, ninguém precisa limpar nada: passado o prazo, ela volta sozinha à fila. E se o processo antigo só estava lento e responder atrasado, o resultado dele é descartado, porque o número da tentativa já mudou.

### Pelo menos uma vez

Nenhum sistema de webhook garante entrega **exatamente** uma vez: se a confirmação se perde na volta, só resta enviar de novo. Por isso o cabeçalho `webhook-id` é igual em todas as tentativas, e o destino deve ignorar um id que já processou.

### SSRF

Se qualquer endereço fosse aceito, alguém poderia cadastrar um IP interno e ler a resposta pelo painel. O Carteiro resolve o nome, confere se todos os IPs são públicos e conecta exatamente no IP conferido. Assim o DNS não consegue responder um endereço na conferência e outro na conexão. Está em [`rede.py`](carteiro/rede.py).

## Conferindo a assinatura em quem recebe

```python
from standardwebhooks import Webhook

evento = Webhook("whsec_...").verify(corpo, cabecalhos)  # levanta erro se não conferir
```

O segredo aparece uma única vez, no cadastro do destino ou na troca. Há bibliotecas do mesmo padrão para outras linguagens, como JavaScript, Java e Go.

## API

| Método | Rota | O que faz |
|---|---|---|
| POST | `/api/destinos` | Cadastra um destino e devolve o segredo |
| GET | `/api/destinos` | Lista os destinos |
| PATCH | `/api/destinos/{id}` | Pausa ou reativa |
| POST | `/api/destinos/{id}/segredo` | Troca o segredo; o anterior vale por mais 24 horas |
| POST | `/api/destinos/{id}/reenviar` | Reenvia tudo o que falhou no destino |
| POST | `/api/eventos` | Publica um evento |
| GET | `/api/entregas?situacao=falhou` | Lista as entregas |
| GET | `/api/entregas/{id}` | Dados e histórico de tentativas |
| POST | `/api/entregas/{id}/reenviar` | Dá mais uma tentativa a uma que falhou |
| GET | `/api/resumo` | Números das últimas 24 horas |

## Configuração

| Variável | Padrão | |
|---|---|---|
| `CARTEIRO_BANCO` | obrigatória | Endereço do PostgreSQL |
| `CARTEIRO_CHAVE_API` | obrigatória | Chave da API e do painel |
| `CARTEIRO_PORTA` | 8000 | |
| `CARTEIRO_MAX_TENTATIVAS` | 8 | |
| `CARTEIRO_ESPERA_BASE_S` | 10 | Primeira espera; triplica a cada falha |
| `CARTEIRO_TEMPO_LIMITE_S` | 10 | Tempo máximo de cada envio |
| `CARTEIRO_SIMULTANEAS` | 20 | Envios ao mesmo tempo por instância |
| `CARTEIRO_GUARDAR_DIAS` | 30 | Apaga eventos concluídos mais antigos; 0 guarda para sempre |
| `CARTEIRO_PERMITIR_REDE_INTERNA` | false | Só para desenvolvimento |
| `CARTEIRO_DEMO` | false | Liga os destinos de exemplo |

## Testes

Rodam contra um PostgreSQL e um servidor HTTP de verdade, sem simular o banco.

```bash
docker run -d -p 5432:5432 -e POSTGRES_USER=carteiro -e POSTGRES_PASSWORD=carteiro \
  -e POSTGRES_DB=carteiro_teste postgres:16-alpine

pip install --upgrade pip
pip install -e . --group dev
pytest
```

## Limitações

- Há uma única chave de API, sem separação por cliente.
- Os segredos ficam em texto no banco, porque são necessários para assinar. Em produção, vale cifrá-los.
- A `Idempotency-Key` é esquecida junto com o evento, na limpeza.
- A ordem de chegada não é garantida: um evento que falhou chega depois dos seguintes.

## Tecnologias

Python 3.12+, FastAPI, PostgreSQL, psycopg 3, httpx, pytest, Ruff, Docker e GitHub Actions. O painel é HTML, CSS e JavaScript puros. Fonte [Archivo](https://github.com/Omnibus-Type/Archivo), sob licença OFL.

## Autor

**Thiago Silva**: desenvolvedor full stack no Observatório Econômico do Recife e estudante de Ciência da Computação na UNINASSAU.
