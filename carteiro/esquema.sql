create table if not exists destinos (
  id         uuid primary key default gen_random_uuid(),
  nome       text not null,
  url        text not null,
  segredo    text not null,
  tipos      text[] not null default '{}',  -- vazio: recebe todos os eventos
  ativo      boolean not null default true,
  criado_em  timestamptz not null default now()
);

-- Na troca de segredo, o anterior continua assinando por um tempo.
alter table destinos add column if not exists segredo_anterior text;
alter table destinos add column if not exists segredo_anterior_ate timestamptz;

create table if not exists eventos (
  id                 uuid primary key,
  tipo               text not null,
  dados              jsonb not null,
  corpo              text not null,  -- texto exato que é assinado e enviado
  chave_idempotencia text unique,
  criado_em          timestamptz not null default now()
);

create table if not exists entregas (
  id           uuid primary key default gen_random_uuid(),
  evento_id    uuid not null references eventos(id),
  destino_id   uuid not null references destinos(id),
  situacao     text not null default 'pendente'
               check (situacao in ('pendente', 'entregue', 'falhou')),
  tentativas   int not null default 0,
  proxima_em   timestamptz not null default now(),
  criado_em    timestamptz not null default now(),
  concluida_em timestamptz,
  unique (evento_id, destino_id)
);

create index if not exists entregas_fila on entregas (proxima_em) where situacao = 'pendente';
create index if not exists entregas_falhas on entregas (destino_id) where situacao = 'falhou';
create index if not exists eventos_antigos on eventos (criado_em);
create index if not exists entregas_recentes on entregas (criado_em desc);

create table if not exists tentativas (
  entrega_id  uuid not null references entregas(id),
  numero      int not null,
  status_http int,
  erro        text,
  resposta    text,
  duracao_ms  int not null,
  feita_em    timestamptz not null default now(),
  primary key (entrega_id, numero)
);
