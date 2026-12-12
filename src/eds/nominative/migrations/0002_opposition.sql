-- Who opposes being in the warehouse, and whom the warehouse must forget.
--
-- A patient may say it before any deposit speaks of them: the register knows
-- them by the mark of their number, like the table of correspondence, and
-- needs no pseudonym for it.

create table correspondence.opposition (
    number bigint generated always as identity primary key,
    -- Whose numbers the identifier is one of (the catalogue of sources).
    numbering text not null,
    -- The mark that person has, or would have, in `correspondence.person`.
    mark bytea not null check (octet_length(mark) = 32),
    identifier bytea not null,
    -- Whether they oppose, or no longer do.
    opposes boolean not null,
    -- How they said it, and when.
    channel text not null,
    said_on date not null,
    -- The source that deposited it.
    source text not null,
    recorded_at timestamptz not null default now(),
    unique (mark, said_on, opposes, channel, source)
);
comment on table correspondence.opposition is 'All that was said, and never changed: the last word counts';

-- Whoever opposes today: their last word counts, and the same day the
-- opposition does.
create view correspondence.opposed as
select mark
from (
    select distinct on (mark) mark, opposes
    from correspondence.opposition
    order by mark, said_on desc, opposes desc
) as last_word
where opposes;

-- The pseudonyms that stand for nobody any more, and that the warehouse must
-- not hold. They are kept: a warehouse restored from a backup holds them again.
create table correspondence.forgotten (
    pseudonym bytea primary key check (octet_length(pseudonym) = 16),
    was text not null check (was in ('person', 'stay')),
    forgotten_at timestamptz not null default now()
);

-- The account that pseudonymises deletes nobody by itself. These two do it for
-- it, with their owner's rights, and for whoever opposes alone.
create function correspondence.forget_opposed()
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
    people integer;
begin
    with gone as (
        delete from correspondence.person
        where mark in (select mark from correspondence.opposed)
        returning pseudonym
    )
    insert into correspondence.forgotten (pseudonym, was) select pseudonym, 'person' from gone;
    get diagnostics people = row_count;
    return people;
end
$$;

-- A stay may have been another patient's before the hospital gave it to
-- someone who opposes: `stays` names it, and `people` whose it now is.
create function correspondence.forget_stays_of_opposed(stays bytea[], people bytea[])
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
    forgotten integer;
begin
    with gone as (
        delete from correspondence.stay
        where mark in (
            select given.stay
            from unnest(forget_stays_of_opposed.stays, forget_stays_of_opposed.people)
                as given (stay, person)
            join correspondence.opposed on opposed.mark = given.person
        )
        returning pseudonym
    )
    insert into correspondence.forgotten (pseudonym, was) select pseudonym, 'stay' from gone;
    get diagnostics forgotten = row_count;
    return forgotten;
end
$$;
revoke all on function
    correspondence.forget_opposed, correspondence.forget_stays_of_opposed from public;

grant insert, select (mark, said_on, opposes, channel, source) on correspondence.opposition
    to eds_pseudonymisation;
grant select on correspondence.opposed, correspondence.forgotten to eds_pseudonymisation;
grant execute on function
    correspondence.forget_opposed, correspondence.forget_stays_of_opposed
    to eds_pseudonymisation;
