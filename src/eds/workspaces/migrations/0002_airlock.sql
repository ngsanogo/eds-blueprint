-- An export waits here until someone other than its requester accepts it
-- (ADR 37). The file is kept; the checks' report holds no cell of it.

create schema airlock;
comment on schema airlock is 'Exports waiting to leave, and those that have left';
revoke all on schema airlock from public;
grant usage on schema airlock to eds_airlock;

create table airlock.candidate (
    candidate_id bigint generated always as identity primary key,
    project text not null,
    requester text not null check (char_length(requester) between 1 and 80),
    payload text not null check (octet_length(payload) <= 1000000),
    digest text not null check (digest ~ '^[0-9a-f]{64}$'),
    outcome text not null check (outcome in ('pass', 'fail')),
    report text not null check (char_length(report) between 1 and 2000),
    released boolean not null default false,
    approver text,
    reviewer text,
    check (approver is null or approver <> requester),
    check (reviewer is null or reviewer <> requester),
    check (not released or approver is not null),
    check (not released or outcome = 'pass' or reviewer is not null)
);
comment on table airlock.candidate is 'One file asked out, its checks, and who let it go';

create table airlock.alert (
    candidate_id bigint primary key references airlock.candidate,
    raised_at timestamptz not null default now()
);
comment on table airlock.alert is 'A file the checks refused, raised when it was submitted';

create function airlock.guard() returns trigger
language plpgsql as $$
begin
    if tg_op = 'UPDATE' and new.payload is distinct from old.payload then
        raise exception 'EX005' using errcode = '42501';
    end if;
    if new.released and (new.approver is null or new.approver = new.requester) then
        raise exception 'EX002' using errcode = '42501';
    end if;
    if new.released and new.outcome = 'fail'
        and (new.reviewer is null or new.reviewer = new.requester) then
        raise exception 'EX003' using errcode = '42501';
    end if;
    return new;
end $$;

create trigger guard
    before insert or update on airlock.candidate
    for each row execute function airlock.guard();

create function airlock.submit(
    project text,
    requester text,
    payload text,
    digest text,
    outcome text,
    report text
) returns bigint
language plpgsql security definer set search_path = pg_catalog, airlock, study as $$
declare
    id bigint;
begin
    if not exists (
        select 1 from study.member
        where slug = project and member = requester and until >= current_date
    ) then
        raise exception 'EX001' using errcode = '42501';
    end if;
    insert into airlock.candidate (project, requester, payload, digest, outcome, report)
    values (project, requester, payload, digest, outcome, report)
    returning candidate_id into id;
    if outcome = 'fail' then
        insert into airlock.alert (candidate_id) values (id);
    end if;
    return id;
end $$;

create function airlock.approve(wanted bigint, who text) returns void
language plpgsql security definer set search_path = pg_catalog, airlock as $$
declare
    held airlock.candidate;
begin
    select * into held from airlock.candidate where candidate_id = wanted;
    if not found then
        raise exception 'EX004' using errcode = 'P0002';
    end if;
    if who = held.requester then
        raise exception 'EX002' using errcode = '42501';
    end if;
    if held.outcome <> 'pass' then
        raise exception 'EX003' using errcode = '42501';
    end if;
    update airlock.candidate
    set approver = who, released = true
    where candidate_id = wanted;
end $$;

create function airlock.review(wanted bigint, who text) returns void
language plpgsql security definer set search_path = pg_catalog, airlock as $$
declare
    held airlock.candidate;
begin
    select * into held from airlock.candidate where candidate_id = wanted;
    if not found then
        raise exception 'EX004' using errcode = 'P0002';
    end if;
    if who = held.requester then
        raise exception 'EX002' using errcode = '42501';
    end if;
    if held.outcome <> 'fail' then
        raise exception 'EX003' using errcode = '42501';
    end if;
    update airlock.candidate
    set reviewer = who, approver = who, released = true
    where candidate_id = wanted;
end $$;

revoke all on function airlock.submit(text, text, text, text, text, text) from public;
revoke all on function airlock.approve(bigint, text) from public;
revoke all on function airlock.review(bigint, text) from public;
grant execute on function airlock.submit(text, text, text, text, text, text) to eds_airlock;
grant execute on function airlock.approve(bigint, text) to eds_airlock;
grant execute on function airlock.review(bigint, text) to eds_airlock;
grant select on airlock.candidate, airlock.alert to eds_airlock;
