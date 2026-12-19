-- The workspaces: for each project a schema of its own, which the copy makes,
-- and the accounts that read it (ADR 38).
--
-- An account is someone's in one project: `eds_m_<project>/<member>`. Whoever
-- works on two projects has two, so that no session ever sees both. It has no
-- right but its project's, `eds_p_<project>`, which reads that schema and
-- nothing else.

create schema study;
comment on schema study is 'Which copy each workspace holds, and who is let in; nothing a member reads';
revoke all on schema study from public;
grant usage on schema study to eds_extraction;

-- The copy the warehouse says it made. A workspace that holds another was
-- brought back from a backup, or left half-way: it is emptied and made again.
create table study.space (
    project text primary key,
    copy uuid not null,
    made_at timestamptz not null default now()
);
grant select, insert, update, delete on study.space to eds_extraction;

-- The copy makes a project's schema, and is its owner.
do $$ begin
    execute format('grant create on database %I to eds_extraction', current_database());
end $$;

-- Only the accounts' owner makes and removes them, through what follows. Each
-- function looks for what it names in `pg_catalog` first: whoever calls one may
-- make temporary types, which an empty path would have put before it.
create function study.reader(project text) returns text
language plpgsql immutable set search_path = pg_catalog, pg_temp as $$
begin
    if project !~ '^[a-z0-9]+(-[a-z0-9]+)*$' or length(project) > 16 then
        raise exception 'not a project' using errcode = '22023';
    end if;
    return 'eds_p_' || project;
end $$;

create function study.account(project text, member text) returns text
language plpgsql immutable set search_path = pg_catalog, pg_temp as $$
begin
    if member !~ '^[a-z0-9][a-z0-9._@-]*$' or length(member) > 40 then
        raise exception 'not a member' using errcode = '22023';
    end if;
    return replace(study.reader(project), 'eds_p_', 'eds_m_') || '/' || member;
end $$;

create function study.open(project text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
    reader text := study.reader(project);
begin
    if not exists (select from pg_roles where rolname = reader) then
        execute format('create role %I nologin', reader);
    end if;
end $$;

create function study.admit(project text, member text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
    account text := study.account(project, member);
begin
    if not exists (select from pg_roles where rolname = account) then
        execute format('create role %I nologin', account);
    end if;
    -- What the account asks is written down, and it cannot say otherwise.
    execute format('alter role %I set pgaudit.log = %L', account, 'read, write');
    execute format(
        'alter role %I set search_path = %I', account, 's_' || replace(project, '-', '_')
    );
    -- Nobody needs them all, and no one may leave the others without any.
    execute format('alter role %I connection limit 5', account);
    -- It reads as its project's, and cannot become it: what it did as that
    -- one would outlast its own right.
    execute format('grant %I to %I with inherit true, set false', study.reader(project), account);
end $$;

-- Someone is let out in two steps, each committed before the next: were their
-- sessions ended first, another could open before the right to it is gone. And
-- what they do to their own account in a session that is open, which keeps
-- others from changing it, does not keep this first step from being done.
create function study.shut_out(project text, member text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
    execute format('revoke %I from %I', study.reader(project), study.account(project, member));
end $$;

-- Nobody reads on in a session that was open, nor from what it had put aside.
-- Returns whether the account is gone: one that an administrator gave something
-- to is kept, with no right to anything here.
create function study.remove(project text, member text) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
    account text := study.account(project, member);
begin
    -- Only who has an account's rights ends its sessions. They are borrowed for
    -- that alone, now that it reads nothing: nobody has those of every project.
    execute format('grant %I to %I with inherit true, set false', account, current_user);
    perform pg_terminate_backend(pid, 5000) from pg_stat_activity where usename = account;
    execute format('revoke %I from %I granted by %I', account, current_user, current_user);
    execute format('alter role %I nologin', account);
    begin
        execute format('drop role %I', account);
        return true;
    exception when dependent_objects_still_exist then
        -- Lent by someone else too, it would still read.
        if exists (
            select from pg_roles
            where rolname = study.reader(project) and pg_has_role(account, oid, 'member')
        ) then
            raise;
        end if;
        return false;
    end;
end $$;

-- Once nobody is left in it, nor anything to read.
create function study.close(project text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
    execute format('drop role if exists %I', study.reader(project));
end $$;

revoke all on all functions in schema study from public;
grant execute on function study.open(text), study.admit(text, text), study.shut_out(text, text),
    study.remove(text, text), study.close(text) to eds_extraction;
