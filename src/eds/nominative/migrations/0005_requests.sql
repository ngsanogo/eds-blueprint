-- An identity is looked up for a request that one person recorded and another
-- accepted. The request says beforehand whom it is about: what is looked up
-- is what the second person saw, and nothing else.
--
-- The service that calls these functions says who its user is, as the
-- identity provider told it. The rules are held here all the same.
--
-- What keeps a call from being answered has a code of its own, which
-- `requests.py` reads:
--   ER001 no such request            ER004 the same person cannot decide it
--   ER002 already decided            ER005 not accepted
--   ER003 no longer open             ER006 recorded by someone else
--   ER007 the keys are not those of this table, or nobody is in it

-- Someone, by the name they sign in with. It goes in the server's log.
create domain correspondence.member as text check (value ~ '^[^[:cntrl:][:space:]]{1,255}$');

create table correspondence.request (
    number bigint generated always as identity primary key,
    -- The purposes the référentiel gives (5.5, SEC-REI-1 to SEC-REI-3), and no other.
    purpose text not null check (purpose in (
        'study-recontact', 'genetic-finding', 'incidental-finding', 'health-risk',
        'exercise-of-rights', 'medical-emergency'
    )),
    -- What the hospital files it under: the number of a letter, of a protocol.
    reference text not null check (reference ~ '^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$'),
    -- How many people it names, some of whom may be unknown here.
    people integer not null check (people > 0),
    recorded_by correspondence.member not null,
    recorded_at timestamptz not null default now(),
    decided_by correspondence.member,
    decided_at timestamptz,
    accepted boolean,
    -- Undecided, it lapses after a month; accepted, it opens identities for a week.
    open_until timestamptz not null default now() + interval '30 days',
    check (num_nulls(decided_by, decided_at, accepted) in (0, 3)),
    check (lower(decided_by) <> lower(recorded_by))
);
comment on table correspondence.request is 'Never deleted: who asked for identities, why, and who accepted it';

-- Whom a request names, for as long as it is open: by their pseudonym or, when
-- they exercise their rights, by the number the hospital knows them by.
create table correspondence.subject (
    number bigint generated always as identity primary key,
    request bigint not null references correspondence.request,
    pseudonym bytea check (octet_length(pseudonym) = 16),
    numbering text,
    -- The mark that person has, or would have, in `correspondence.person`.
    mark bytea check (octet_length(mark) = 32),
    identifier bytea,
    check (num_nulls(numbering, mark, identifier) = case when pseudonym is null then 0 else 3 end),
    unique (request, pseudonym),
    unique (request, mark)
);

-- Each time the identities of a request were opened. Until now nobody could
-- sign in to do it: this register is empty, or what follows fails.
drop function correspondence.consult;
alter table correspondence.consultation
    drop column purpose,
    drop column request,
    drop column asked_by;
alter table correspondence.consultation
    add column request bigint not null references correspondence.request;

create function correspondence.ask(
    member correspondence.member, purpose text, reference text,
    pseudonyms bytea[], numberings text[], marks bytea[], identifiers bytea[],
    sealed_under bytea
)
returns bigint
language plpgsql security definer set search_path = ''
as $$
declare
    given bigint;
    total integer := cardinality(ask.pseudonyms) + cardinality(ask.marks);
begin
    -- A renewal of the keys waits for this, and this for a renewal: nobody is
    -- named by a mark that the table no longer uses.
    perform from correspondence.sealed_with where mark = ask.sealed_under for share;
    if not found then
        raise exception 'these keys are not those of the table' using errcode = 'ER007';
    end if;
    -- Someone's rights are exercised from who they are, and everything else
    -- starts from a pseudonym: no purpose serves to go both ways.
    if cardinality(case when ask.purpose = 'exercise-of-rights' then ask.pseudonyms else ask.marks end) > 0
    then
        raise exception 'this purpose does not name people that way' using errcode = 'check_violation';
    end if;
    insert into correspondence.request (purpose, reference, people, recorded_by)
    values (ask.purpose, ask.reference, total, ask.member)
    returning number into given;
    insert into correspondence.subject (request, pseudonym)
    select given, named.pseudonym from unnest(ask.pseudonyms) as named (pseudonym);
    insert into correspondence.subject (request, numbering, mark, identifier)
    select given, named.numbering, named.mark, named.identifier
    from unnest(ask.numberings, ask.marks, ask.identifiers) as named (numbering, mark, identifier);
    raise log 'identities asked for by %: request %, purpose %, reference %, people %',
        ask.member, given, ask.purpose, ask.reference, total;
    return given;
end
$$;

create function correspondence.decide(
    member correspondence.member, request bigint, accepted boolean
)
returns void
language plpgsql security definer set search_path = ''
as $$
declare
    asked correspondence.request;
begin
    select * into asked from correspondence.request where number = decide.request for update;
    if not found then
        raise exception 'no such request' using errcode = 'ER001';
    elsif asked.decided_at is not null then
        raise exception 'already decided' using errcode = 'ER002';
    elsif asked.open_until <= now() then
        raise exception 'no longer open' using errcode = 'ER003';
    elsif lower(asked.recorded_by) = lower(decide.member) then
        raise exception 'the same person cannot decide it' using errcode = 'ER004';
    end if;
    update correspondence.request
    set decided_by = decide.member, decided_at = now(), accepted = decide.accepted,
        open_until = now() + case when decide.accepted then interval '7 days' else interval '0' end
    where number = decide.request;
    raise log 'request % % by %', decide.request,
        case when decide.accepted then 'accepted' else 'refused' end, decide.member;
end
$$;

-- The only way to an identity: it answers once it has written down for which
-- request. A caller may undo that line by undoing its transaction, and cannot
-- undo the one in the server's log.
create function correspondence.consult(member correspondence.member, request bigint)
returns setof correspondence.person
language plpgsql security definer set search_path = ''
as $$
declare
    asked correspondence.request;
    found_people integer;
begin
    select * into asked from correspondence.request where number = consult.request;
    if not found then
        raise exception 'no such request' using errcode = 'ER001';
    elsif lower(asked.recorded_by) <> lower(consult.member) then
        raise exception 'recorded by someone else' using errcode = 'ER006';
    elsif asked.accepted is not true then
        raise exception 'not accepted' using errcode = 'ER005';
    elsif asked.open_until <= now() then
        raise exception 'no longer open' using errcode = 'ER003';
    end if;
    return query
    select person.*
    from correspondence.person
    where person.pseudonym in (
            select subject.pseudonym from correspondence.subject where subject.request = asked.number
        )
        or person.mark in (
            select subject.mark from correspondence.subject where subject.request = asked.number
        );
    get diagnostics found_people = row_count;
    insert into correspondence.consultation (request, people) values (asked.number, found_people);
    raise log 'identities consulted by %: request %, purpose %, reference %, people %',
        consult.member, asked.number, asked.purpose, asked.reference, found_people;
end
$$;

-- Whom a request named is of no use once it is closed, and is not kept. The
-- request is: it says how many they were. Run every night.
create function correspondence.close_requests()
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
    closed integer;
begin
    delete from correspondence.subject
    using correspondence.request
    where request.number = subject.request and request.open_until <= now();
    get diagnostics closed = row_count;
    return closed;
end
$$;

revoke all on function
    correspondence.ask, correspondence.decide, correspondence.consult, correspondence.close_requests
    from public;
grant execute on function correspondence.ask, correspondence.decide, correspondence.consult
    to eds_reidentification;
-- Whoever decides sees whom the request names.
grant select on correspondence.request, correspondence.subject to eds_reidentification;
grant execute on function correspondence.close_requests to eds_pseudonymisation;

-- The numbers requests name are sealed like the rest, and renewed with it.
alter table correspondence.renewal add column asked bigint not null default 0;
grant select, update (mark, identifier) on correspondence.subject to eds_renewal;
