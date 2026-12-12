-- The correspondence between the numbers a hospital gives and the pseudonyms
-- its warehouse knows people by. It exists in the nominative zone's database
-- and in no other.
--
-- Every identifier and every identity is sealed before it comes here, with a
-- key this database never sees (`keys.py`): a `mark` finds a row again, and
-- says nothing of it. What is in the clear is what links rows together.

create schema correspondence;
comment on schema correspondence is 'Who is behind each pseudonym, sealed';

-- Which keys sealed the rest: opened with others, every identifier would look
-- new, and everyone would get a second pseudonym.
create table correspondence.sealed_with (
    one boolean primary key default true check (one),
    mark bytea not null check (octet_length(mark) = 32),
    sealed bytea not null
);

create table correspondence.person (
    pseudonym bytea primary key check (octet_length(pseudonym) = 16),
    -- Whose numbers the identifier is one of (the catalogue of sources).
    numbering text not null,
    mark bytea not null unique check (octet_length(mark) = 32),
    identifier bytea not null,
    identity bytea not null,
    -- Tells an identity that changed from one that did not, without reading it.
    identity_mark bytea not null check (octet_length(identity_mark) = 32),
    -- The day the source last checked that identity: an older one never replaces it.
    verified_on date not null
);

create table correspondence.stay (
    pseudonym bytea primary key check (octet_length(pseudonym) = 16),
    -- Who forgets a person forgets their stays.
    person bytea not null references correspondence.person on delete cascade,
    numbering text not null,
    mark bytea not null unique check (octet_length(mark) = 32),
    identifier bytea not null
);
create index stay_person on correspondence.stay (person);

create table correspondence.professional (
    pseudonym bytea primary key check (octet_length(pseudonym) = 16),
    mark bytea not null unique check (octet_length(mark) = 32),
    identifier bytea not null
);

-- Every time identities were asked for: who, when, why, and how many people.
create table correspondence.consultation (
    number bigint generated always as identity primary key,
    asked_at timestamptz not null default now(),
    asked_by text not null default session_user,
    -- The purposes the référentiel gives (5.5, SEC-REI-1, SEC-REI-3), and no other.
    purpose text not null check (purpose in (
        'study-recontact', 'genetic-finding', 'incidental-finding', 'health-risk',
        'exercise-of-rights', 'medical-emergency'
    )),
    -- The recorded request it answers.
    request text not null check (request ~ '^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$'),
    people integer not null
);

-- The only way to an identity: it answers once it has written down why. It
-- runs with its owner's rights, and its caller has none on the tables. The
-- server's log says it too: a caller may undo a line of the register by
-- undoing its transaction, and cannot undo that one.
create function correspondence.consult(
    purpose text, request text, pseudonyms bytea[], marks bytea[]
)
returns setof correspondence.person
language plpgsql security definer set search_path = ''
as $$
declare
    people integer;
begin
    return query
    select person.*
    from correspondence.person
    where person.pseudonym = any (consult.pseudonyms) or person.mark = any (consult.marks);
    get diagnostics people = row_count;
    insert into correspondence.consultation (purpose, request, people)
    values (consult.purpose, consult.request, people);
    raise log 'identities consulted by %: purpose %, request %, people %',
        session_user, consult.purpose, consult.request, people;
end
$$;
revoke all on function correspondence.consult from public;

-- Two accounts, neither of which a warehouse knows. The one that pseudonymises
-- writes identities and cannot read them back; the one that re-identifies
-- reads them by the function above, and changes nothing.
do $$
begin
    if not exists (select from pg_roles where rolname = 'eds_pseudonymisation') then
        create role eds_pseudonymisation nologin;
    end if;
    if not exists (select from pg_roles where rolname = 'eds_reidentification') then
        create role eds_reidentification nologin;
    end if;
end
$$;

grant usage on schema correspondence to eds_pseudonymisation, eds_reidentification;

grant select, insert on correspondence.sealed_with to eds_pseudonymisation;
grant insert, select (pseudonym, mark, identity_mark, verified_on),
    update (identity, identity_mark, verified_on) on correspondence.person
    to eds_pseudonymisation;
grant insert, select (pseudonym, person, mark), update (person) on correspondence.stay
    to eds_pseudonymisation;
grant insert, select (pseudonym, mark) on correspondence.professional to eds_pseudonymisation;

grant select on correspondence.sealed_with to eds_reidentification;
grant execute on function correspondence.consult to eds_reidentification;
