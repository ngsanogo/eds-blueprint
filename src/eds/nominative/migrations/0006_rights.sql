-- What someone asks for when they exercise their rights, and what was done of it.
--
-- The request says it, so that the second person accepts it with the rest.
-- Once it is accepted, who recorded it has it carried out: the service of the
-- intake zone does the work in the warehouse, which nobody reaches from here.
--
--   ER008 the request asks for nothing to be carried out
--   ER009 it was already carried out, or is about to be
--   ER010 nobody looked up whom it names

alter table correspondence.request
    -- Their data; to leave the warehouse; to be kept there and used no more; to
    -- be used again. A request recorded before this says none of them.
    add column claim text check (claim in ('access', 'erasure', 'restriction', 'restriction-end')),
    -- The day the hospital received it: the time it has to answer runs from there.
    add column received_on date,
    add check (claim is null or purpose = 'exercise-of-rights'),
    add check (num_nulls(claim, received_on) in (0, 2)),
    add check (received_on <= recorded_at::date + 1);

create table correspondence.exercise (
    request bigint primary key references correspondence.request,
    -- How many of those it names the table knew that day: the others are not in the warehouse.
    people integer not null,
    asked_at timestamptz not null default now(),
    -- When the warehouse had answered.
    done_at timestamptz check (done_at >= asked_at),
    -- When the team had a copy in hand, to give to who asked: until then nobody was answered.
    handed_at timestamptz check (handed_at >= done_at)
);
comment on table correspondence.exercise is 'Never deleted: the rights exercised, and when';

-- A restriction is said once, like an opposition, and holds whatever is
-- deposited later: the same register keeps both words, apart.
alter table correspondence.opposition
    add column about text not null default 'presence' check (about in ('presence', 'use'));
comment on table correspondence.opposition is
    'All that was said of being in the warehouse, and of being used there; never changed';

create or replace view correspondence.opposed as
select mark
from (
    select distinct on (mark) mark, opposes
    from correspondence.opposition
    where about = 'presence'
    order by mark, said_on desc, opposes desc
) as last_word
where opposes;

-- The team alone says this, one request after another: the last one counts,
-- the same day too.
create view correspondence.restricted as
select mark
from (
    select distinct on (mark) mark, opposes
    from correspondence.opposition
    where about = 'use'
    order by mark, number desc
) as last_word
where opposes;

-- Whose numbers people are known by here: a source that left the catalogue
-- leaves its patients, and their rights, until their data go. The index gives
-- each numbering in one step, however many people bear it.
create index person_numbering on correspondence.person (numbering);
create function correspondence.numberings()
returns setof text
language sql stable security definer set search_path = ''
as $$
    with recursive known as (
        (select numbering from correspondence.person order by numbering limit 1)
        union all
        select (
            select person.numbering from correspondence.person
            where person.numbering > known.numbering
            order by person.numbering limit 1
        )
        from known where known.numbering is not null
    )
    select numbering from known where numbering is not null
$$;

-- The pseudonyms the warehouse keeps, and shows nobody.
create function correspondence.withheld()
returns setof bytea
language sql stable security definer set search_path = ''
as $$
    select person.pseudonym
    from correspondence.person join correspondence.restricted using (mark)
$$;

-- Those who said their data may be used again. The warehouse is told both: a
-- name missing from a list says nothing, and shows nobody again.
create function correspondence.released()
returns setof bytea
language sql stable security definer set search_path = ''
as $$
    select person.pseudonym
    from correspondence.person
    join (
        select distinct on (mark) mark, opposes
        from correspondence.opposition
        where about = 'use'
        order by mark, number desc
    ) as last_word using (mark)
    where not opposes
$$;

-- How many requests had someone forgotten, withheld or shown again. The
-- warehouse remembers it: a register that says fewer comes from a backup.
create function correspondence.exercised()
returns bigint
language sql stable security definer set search_path = ''
as $$
    select count(*)
    from correspondence.exercise join correspondence.request on request.number = exercise.request
    where request.claim <> 'access'
$$;

drop function correspondence.ask;
create function correspondence.ask(
    member correspondence.member, purpose text, reference text, claim text, received_on date,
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
    if ask.purpose = 'exercise-of-rights' and ask.claim is null then
        raise exception 'it does not say what they ask for' using errcode = 'check_violation';
    end if;
    insert into correspondence.request (purpose, reference, claim, received_on, people, recorded_by)
    values (ask.purpose, ask.reference, ask.claim, ask.received_on, total, ask.member)
    returning number into given;
    insert into correspondence.subject (request, pseudonym)
    select given, named.pseudonym from unnest(ask.pseudonyms) as named (pseudonym);
    insert into correspondence.subject (request, numbering, mark, identifier)
    select given, named.numbering, named.mark, named.identifier
    from unnest(ask.numberings, ask.marks, ask.identifiers) as named (numbering, mark, identifier);
    raise log 'identities asked for by %: request %, purpose %, reference %, people %',
        ask.member, given, ask.purpose || coalesce(' (' || ask.claim || ')', ''), ask.reference, total;
    return given;
end
$$;

-- Has an accepted request carried out, once. Whoever asks to leave opposes
-- being in the warehouse from that day, whoever asks for a restriction being
-- used there: `opposing` is the number of each, as the register of oppositions
-- seals it, beside its mark.
create function correspondence.carry_out(
    member correspondence.member, request bigint, marks bytea[], opposing bytea[],
    sealed_under bytea
)
returns void
language plpgsql security definer set search_path = ''
as $$
declare
    asked correspondence.request;
    known integer;
begin
    -- As above: nothing is sealed with keys a renewal is putting away.
    perform from correspondence.sealed_with where mark = carry_out.sealed_under for share;
    if not found then
        raise exception 'these keys are not those of the table' using errcode = 'ER007';
    end if;
    -- Two at once: the second waits, and finds it done.
    select * into asked from correspondence.request where number = carry_out.request for update;
    if not found then
        raise exception 'no such request' using errcode = 'ER001';
    elsif lower(asked.recorded_by) <> lower(carry_out.member) then
        raise exception 'recorded by someone else' using errcode = 'ER006';
    elsif asked.accepted is not true then
        raise exception 'not accepted' using errcode = 'ER005';
    elsif asked.open_until <= now() then
        raise exception 'no longer open' using errcode = 'ER003';
    elsif asked.claim is null then
        raise exception 'nothing to carry out' using errcode = 'ER008';
    elsif exists (select from correspondence.exercise where exercise.request = asked.number) then
        raise exception 'already carried out' using errcode = 'ER009';
    -- A number typed wrong is someone else's, and only a name shows it. A copy
    -- names them when it is handed over.
    elsif asked.claim <> 'access'
        and not exists (select from correspondence.consultation where consultation.request = asked.number)
    then
        raise exception 'nobody looked them up' using errcode = 'ER010';
    end if;
    select count(*) into known
    from correspondence.person
    join correspondence.subject using (mark)
    where subject.request = asked.number;
    if asked.claim <> 'access' then
        insert into correspondence.opposition
            (numbering, mark, identifier, about, opposes, channel, said_on, source)
        select subject.numbering, subject.mark, given.identifier,
            case asked.claim when 'erasure' then 'presence' else 'use' end,
            asked.claim <> 'restriction-end', 'demande', current_date,
            'request ' || asked.number
        from unnest(carry_out.marks, carry_out.opposing) as given (mark, identifier)
        join correspondence.subject using (mark)
        where subject.request = asked.number;
        if (select count(*) from correspondence.opposition
            where source = 'request ' || asked.number) <> asked.people then
            raise exception 'these are not the people of the request' using errcode = 'check_violation';
        end if;
    end if;
    insert into correspondence.exercise (request, people) values (asked.number, known);
    raise log 'rights exercised, told by %: request %, %, reference %, people %',
        carry_out.member, asked.number, asked.claim, asked.reference, known;
end
$$;

-- What the service of the intake zone has to do in the warehouse: whose data
-- to take a copy of, for as long as the request is open, and what else is left.
create function correspondence.to_carry_out()
returns table (request bigint, claim text, done boolean, pseudonyms bytea[])
language sql stable security definer set search_path = ''
as $$
    select request.number, request.claim, exercise.done_at is not null,
        case when request.claim = 'access' then array(
            select person.pseudonym
            from correspondence.person join correspondence.subject using (mark)
            where subject.request = request.number
            order by subject.number
        ) end
    from correspondence.exercise join correspondence.request on request.number = exercise.request
    where case request.claim
        when 'access' then request.open_until > now()
        else exercise.done_at is null
    end
    order by request.number
$$;

-- The warehouse has answered. Only the first time counts.
create function correspondence.carried_out(request bigint)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
    update correspondence.exercise set done_at = now()
    where exercise.request = carried_out.request and done_at is null;
    if found then
        raise log 'rights exercised: request % is carried out', carried_out.request;
    end if;
end
$$;

-- The team has the copy someone asked for, which is done by then even if the
-- service that made it has not said so yet. Only the first time counts.
create function correspondence.handed_over(member correspondence.member, request bigint)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
    update correspondence.exercise set handed_at = now(), done_at = coalesce(done_at, now())
    from correspondence.request
    where exercise.request = handed_over.request and request.number = exercise.request
        and request.claim = 'access' and lower(request.recorded_by) = lower(handed_over.member)
        and handed_at is null;
    if found then
        raise log 'rights exercised: the copy of request % is handed to %',
            handed_over.request, handed_over.member;
    end if;
end
$$;

-- Whether who recorded a request saw whom it names.
create function correspondence.looked_up(request bigint)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select from correspondence.consultation where consultation.request = looked_up.request
    )
$$;

revoke all on function
    correspondence.handed_over, correspondence.looked_up,
    correspondence.ask, correspondence.carry_out, correspondence.to_carry_out,
    correspondence.carried_out, correspondence.withheld, correspondence.released,
    correspondence.numberings, correspondence.exercised
    from public;
grant execute on function
    correspondence.ask, correspondence.carry_out, correspondence.numberings,
    correspondence.handed_over, correspondence.looked_up
    to eds_reidentification;
grant select on correspondence.exercise to eds_reidentification;
-- A source says who opposes being in the warehouse, and nothing of their data's use.
revoke insert on correspondence.opposition from eds_pseudonymisation;
grant insert (numbering, mark, identifier, opposes, channel, said_on, source)
    on correspondence.opposition to eds_pseudonymisation;
grant execute on function
    correspondence.to_carry_out, correspondence.carried_out, correspondence.withheld,
    correspondence.released, correspondence.exercised
    to eds_pseudonymisation;
