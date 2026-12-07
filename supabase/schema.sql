-- Repo Runner Faz 3: merkezi tarif veritabani (Supabase / Postgres).
-- Env DEGERLERI asla saklanmaz: yalniz anahtar adlari (env_keys).

create table if not exists public.recipes (
  id uuid primary key default gen_random_uuid(),
  repo text not null check (repo = lower(repo) and repo ~ '^[a-z0-9_.-]+/[a-z0-9_.-]+$'),
  commit text check (commit is null or commit ~ '^[0-9a-f]{7,40}$'),
  framework text,
  install_command text,
  run_command text,
  port integer check (port is null or port between 1 and 65535),
  entrypoint text,
  is_standard boolean default true,
  services jsonb not null default '[]'::jsonb,
  runtime jsonb not null default '{}'::jsonb,
  env_keys text[] not null default '{}',
  os text,
  author uuid default auth.uid() references auth.users (id),
  created_at timestamptz not null default now()
);
create index if not exists recipes_repo_created on public.recipes (repo, created_at desc);

create table if not exists public.runs (
  id uuid primary key default gen_random_uuid(),
  recipe_id uuid not null references public.recipes (id) on delete cascade,
  status text not null check (status in ('SUCCESS', 'FAILED', 'STOPPED')),
  os text,
  duration_s real,
  author uuid default auth.uid() references auth.users (id),
  created_at timestamptz not null default now()
);

-- Okuma herkese acik; yazma yalniz GitHub OAuth ile giris yapmis kullanici, yalniz kendi adina.
alter table public.recipes enable row level security;
alter table public.runs enable row level security;

create policy recipes_read on public.recipes for select using (true);
create policy recipes_insert on public.recipes for insert to authenticated with check (author = auth.uid());
create policy recipes_delete_own on public.recipes for delete to authenticated using (author = auth.uid());

create policy runs_read on public.runs for select using (true);
create policy runs_insert on public.runs for insert to authenticated with check (author = auth.uid());
