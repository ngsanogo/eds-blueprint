-- A request may say what happened to the people it is about, when nobody can
-- name them: medical criteria, which the service of the intake zone looks for
-- in the warehouse. Whom it finds is settled before anyone accepts.
--
-- How many they are tells of a person as soon as the criteria are narrow
-- enough. So whoever wrote the criteria learns nothing of it, not even that
-- there is nobody, until someone else has accepted.
--
--   ER011 the people it describes are not known: nobody can accept it

alter table correspondence.request
    -- Codes and days (`src/eds/intake/criteria.py`). Kept with the request: they name nobody.
    -- At least one says what happened to them. `is true`: an unknown passes a check.
    add column criteria jsonb
        check (criteria is null or (criteria @? 'strict $.having[0]') is true),
    -- How the search ended: `stopped` when it lasted too long, or could not be made.
    add column search text check (search in ('done', 'stopped')),
    -- Its codes that some row of the warehouse bears, and what they mean. Once accepted.
    add column codes jsonb,
    -- How many it describes is written here once accepted, and not before.
    alter column people drop not null,
    drop constraint request_people_check,
    add constraint request_people_check check (people > 0),
    add check (people is not null or criteria is not null),
    add check (criteria is null or (accepted is true) = (people is not null)),
    add check (codes is null or accepted is true),
    add check (criteria is not null or search is null),
    -- Nobody asks for their rights, and nobody is in danger, by their medical criteria.
    add check (criteria is null or purpose in ('study-recontact', 'health-risk'));

-- What the warehouse answered, until someone decides. No account reads it: the
-- function `found` says the count and the codes to who may decide, and `decide`
-- moves it to the request it belongs to.
create table correspondence.selection (
    request bigint primary key references correspondence.request (number),
    people integer not null check (people >= 0),
    -- Nobody when they are too many to be written to.
    pseudonyms bytea[] not null check (cardinality(pseudonyms) in (0, people)),
    codes jsonb not null
);

-- Whether a list was read on a page, or left as a file.
alter table correspondence.consultation add column as_file boolean not null default false;

drop function correspondence.ask;
create function correspondence.ask(
    member correspondence.member, purpose text, reference text, claim text, received_on date,
    criteria jsonb, pseudonyms bytea[], numberings text[], marks bytea[], identifiers bytea[],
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
    if ask.purpose = 'exercise-of-rights' and ask.claim is null then
        raise exception 'it does not say what they ask for' using errcode = 'check_violation';
    end if;
    if ask.criteria is not null then
        if total > 0 then
            raise exception 'it names people, and describes others' using errcode = 'check_violation';
        end if;
        total := null;
    end if;
    insert into correspondence.request
        (purpose, reference, claim, received_on, criteria, people, recorded_by)
    values
        (ask.purpose, ask.reference, ask.claim, ask.received_on, ask.criteria, total, ask.member)
    returning number into given;
    insert into correspondence.subject (request, pseudonym)
    select given, named.pseudonym from unnest(ask.pseudonyms) as named (pseudonym);
    insert into correspondence.subject (request, numbering, mark, identifier)
    select given, named.numbering, named.mark, named.identifier
    from unnest(ask.numberings, ask.marks, ask.identifiers) as named (numbering, mark, identifier);
    raise log 'identities asked for by %: request %, purpose %, reference %, people %',
        ask.member, given, ask.purpose || coalesce(' (' || ask.claim || ')', ''), ask.reference,
        coalesce(total::text, 'to be looked for');
    return given;
end
$$;

create or replace function correspondence.decide(
    member correspondence.member, request bigint, accepted boolean
)
returns void
language plpgsql security definer set search_path = ''
as $$
declare
    asked correspondence.request;
    described correspondence.selection;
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
    if asked.criteria is not null then
        delete from correspondence.selection where selection.request = asked.number
        returning * into described;
        if decide.accepted and coalesce(cardinality(described.pseudonyms), 0) = 0 then
            raise exception 'the people it describes are not known' using errcode = 'ER011';
        elsif decide.accepted then
            insert into correspondence.subject (request, pseudonym)
            select asked.number, named.pseudonym
            from unnest(described.pseudonyms) as named (pseudonym);
        end if;
    end if;
    update correspondence.request
    set decided_by = decide.member, decided_at = now(), accepted = decide.accepted,
        people = case when decide.accepted then coalesce(described.people, people) else people end,
        codes = case when decide.accepted then described.codes end,
        open_until = now() + case when decide.accepted then interval '7 days' else interval '0' end
    where number = decide.request;
    raise log 'request % % by %', decide.request,
        case when decide.accepted then 'accepted' else 'refused' end, decide.member;
end
$$;

-- What the second person decides on: nothing is said to who wrote the criteria.
create function correspondence.found(member correspondence.member, request bigint)
returns table (people integer, codes jsonb)
language sql stable security definer set search_path = ''
as $$
    select selection.people, selection.codes
    from correspondence.selection
    join correspondence.request on request.number = selection.request
    where request.number = found.request and lower(request.recorded_by) <> lower(found.member)
        and request.decided_at is null and request.open_until > now()
$$;

-- As before, but for two things. Whoever opposed being in the warehouse is not
-- given any more where the warehouse chose them, nor where a research is to
-- write to them, even if it happened since it was accepted; nor is, for a
-- research, whoever had the use of their data restricted. And a list that leaves
-- as a file is told apart.
drop function correspondence.consult;
create function correspondence.consult(
    member correspondence.member, request bigint, as_file boolean
)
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
    where (
            person.pseudonym in (
                select subject.pseudonym from correspondence.subject
                where subject.request = asked.number
            )
            or person.mark in (
                select subject.mark from correspondence.subject where subject.request = asked.number
            )
        )
        and (
            (asked.criteria is null and asked.purpose <> 'study-recontact')
            or person.mark not in (select opposed.mark from correspondence.opposed)
        )
        and (
            asked.purpose <> 'study-recontact'
            or person.mark not in (select restricted.mark from correspondence.restricted)
        );
    get diagnostics found_people = row_count;
    insert into correspondence.consultation (request, people, as_file)
    values (asked.number, found_people, consult.as_file);
    raise log 'identities % by %: request %, purpose %, reference %, people %',
        case when consult.as_file then 'taken as a file' else 'consulted' end,
        consult.member, asked.number, asked.purpose, asked.reference, found_people;
end
$$;

-- What the service of the intake zone has to look for in the warehouse.
create function correspondence.to_select()
returns table (request bigint, criteria jsonb)
language sql stable security definer set search_path = ''
as $$
    select request.number, request.criteria
    from correspondence.request
    where request.criteria is not null and request.search is null
        and request.decided_at is null and request.open_until > now()
    order by request.number
$$;

-- The warehouse has answered, once: `how_many` people, and who they are unless
-- they are too many. Whoever decides is told, and nobody else.
create function correspondence.selected(
    request bigint, how_many integer, pseudonyms bytea[], codes jsonb
)
returns void
language plpgsql security definer set search_path = ''
as $$
declare
    known bytea[];
begin
    update correspondence.request set search = 'done'
    where number = selected.request and criteria is not null and search is null
        and decided_at is null and open_until > now();
    if not found then
        return;
    end if;
    -- Whoever left since is not here any more, and the warehouse may be late to
    -- learn that someone objects: this holds from the minute they said it.
    select coalesce(array_agg(person.pseudonym order by person.pseudonym), '{}') into known
    from correspondence.person
    where person.pseudonym = any(selected.pseudonyms)
        and person.mark not in (
            select restricted.mark from correspondence.restricted
            union all select opposed.mark from correspondence.opposed
        );
    insert into correspondence.selection (request, people, pseudonyms, codes)
    values (
        selected.request,
        case
            when selected.how_many > cardinality(selected.pseudonyms) then selected.how_many
            else cardinality(known)
        end,
        known, selected.codes
    );
    raise log 'request %: the people it describes were looked for', selected.request;
end
$$;

-- There is no answer, and there will be none: the request ends there, or it
-- would be looked for again until it lapses, before all those that follow.
create function correspondence.search_stopped(request bigint)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
    update correspondence.request set search = 'stopped', open_until = now()
    where number = search_stopped.request and criteria is not null and search is null
        and decided_at is null and open_until > now();
end
$$;

-- As before, and what was found for a request that nobody decided on in time.
create or replace function correspondence.close_requests()
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
    closed integer;
begin
    delete from correspondence.selection
    using correspondence.request
    where request.number = selection.request and request.open_until <= now();
    delete from correspondence.subject
    using correspondence.request
    where request.number = subject.request and request.open_until <= now();
    get diagnostics closed = row_count;
    return closed;
end
$$;

revoke all on function
    correspondence.ask, correspondence.found, correspondence.consult, correspondence.to_select,
    correspondence.selected, correspondence.search_stopped
    from public;
grant execute on function correspondence.ask, correspondence.found, correspondence.consult
    to eds_reidentification;
grant execute on function
    correspondence.to_select, correspondence.selected, correspondence.search_stopped
    to eds_pseudonymisation;
