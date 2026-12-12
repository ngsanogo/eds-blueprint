-- One schema per project, created when the project is extracted (ADR 34).
-- The shared schema holds nothing a member reads: membership is asked for
-- through the function, and the project's tables live in their own schema.

create schema study;
comment on schema study is 'Nothing of a project: the function that opens a schema, and who may read it';
revoke all on schema study from public;
grant usage on schema study to eds_extraction;

create table study.member (
    slug text not null,
    member text not null,
    until date not null,
    primary key (slug, member)
);
revoke all on study.member from public;

create function study.open(wanted text) returns void
language plpgsql security definer set search_path = pg_catalog, study as $$
declare
    schema_name text;
begin
    if wanted !~ '^[a-z][a-z0-9-]{0,40}$' then
        raise exception 'PJ003' using errcode = '22023';
    end if;
    schema_name := 's_' || replace(wanted, '-', '_');
    execute format('create schema if not exists %I', schema_name);
    execute format('revoke all on schema %I from public', schema_name);
    execute format('grant usage, create on schema %I to eds_extraction', schema_name);
end $$;

create function study.admit(wanted text, who text, until date) returns void
language plpgsql security definer set search_path = pg_catalog, study as $$
declare
    schema_name text;
    role_name text;
begin
    if wanted !~ '^[a-z][a-z0-9-]{0,40}$' or who !~ '^[a-z][a-z0-9-]{0,40}$' then
        raise exception 'PJ004' using errcode = '22023';
    end if;
    schema_name := 's_' || replace(wanted, '-', '_');
    role_name := 'eds_m_' || replace(who, '-', '_');
    if not exists (select 1 from pg_namespace where nspname = schema_name) then
        raise exception 'PJ003' using errcode = 'P0002';
    end if;
    if not exists (select 1 from pg_roles where rolname = role_name) then
        execute format('create role %I nologin', role_name);
    end if;
    execute format('grant usage on schema %I to %I', schema_name, role_name);
    insert into study.member (slug, member, until) values (wanted, who, until)
    on conflict (slug, member) do update set until = excluded.until;
end $$;

revoke all on function study.open(text) from public;
revoke all on function study.admit(text, text, date) from public;
grant execute on function study.open(text) to eds_extraction;
grant execute on function study.admit(text, text, date) to eds_extraction;
