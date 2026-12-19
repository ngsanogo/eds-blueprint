-- The projects that work on the warehouse's data, and the numbers drawn for
-- each (ADR 38).
--
-- Who is who in a project stays here: its workspace is given the numbers
-- drawn for it, and never one of the warehouse's. They are kept as long as the
-- project lasts, so that the same person, and the same stay, bear the same
-- ones each time its data is copied again.

create schema project;
comment on schema project is 'Projects and the numbers drawn for them; nothing a study reads';

-- A row is never deleted: which project worked here, on whose opinion, and when.
create table project.project (
    project_id integer generated always as identity primary key,
    slug text not null check (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$' and length(slug) <= 16),
    title text not null,
    -- Whether it may gain people, and take back who comes back.
    cohort boolean not null,
    opinion text not null,
    opinion_on date not null,
    ends_on date not null check (ends_on >= opinion_on),
    opened_at timestamptz not null default now(),
    closed_at timestamptz,
    -- What the numbers below are drawn with. It leaves this table no more than they say who is who.
    key bigint not null default ('x' || encode(substr(
        sha256(uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid())), 1, 8
    ), 'hex'))::bit(64)::bigint,
    -- How many were drawn: one is never given twice, even once its bearer left.
    people integer not null default 0,
    visits bigint not null default 0,
    -- The day its people were last chosen, and by what. Unless it is a cohort,
    -- nobody comes in after, nor anything that happened to them.
    chosen_on date,
    chosen_for text,
    -- What its workspace holds: which copy, and all that was asked for then.
    -- Empty when it holds none that can be relied on.
    copy uuid,
    scope text,
    copied_at timestamptz,
    check (num_nonnulls(copy, scope, copied_at) in (0, 3)),
    check (num_nonnulls(chosen_on, chosen_for) in (0, 2))
);
create unique index project_open on project.project (slug) where closed_at is null;

-- The number drawn for the nth of a project: another for each n, and which says
-- nothing of n, hence nothing of who came in with whom. A permutation of the
-- numbers of twice `half` bits, in four rounds (Feistel).
create function project.drawn(nth bigint, half integer, key bigint) returns bigint
language plpgsql immutable strict parallel safe as $$
declare
    mask constant bigint := (1::bigint << half) - 1;
    high bigint := (nth - 1) >> half;
    low bigint := (nth - 1) & mask;
    before bigint;
begin
    if nth < 1 or high > mask then
        raise exception 'no number is left to draw' using errcode = '22003';
    end if;
    for turn in 1..4 loop
        before := low;
        low := high # (hashint8extended(low, key # turn) & mask);
        high := before;
    end loop;
    return ((high << half) | low) + 1;
end $$;

create table project.person (
    project_id integer not null references project.project,
    warehouse_id integer not null,
    local_id integer not null check (local_id > 0),
    -- 128 bits of the server's cryptographic generator. Each of the two numbers
    -- it draws has 122 of them, hence both, brought down to what is kept. Nobody
    -- gives one: the accounts below may not write this column.
    pseudonym bytea not null unique default substr(
        sha256(uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid())), 1, 16
    ) check (octet_length(pseudonym) = 16),
    -- Since when they are of the project no longer. Their number is forgotten once
    -- a copy without them has taken the place of the one they were in, and not
    -- before: nothing else says which rows of a workspace are theirs.
    left_at timestamptz,
    primary key (project_id, warehouse_id),
    unique (project_id, local_id)
);
create index person_left on project.person (project_id) where left_at is not null;
comment on table project.person is 'Who is who in each project; never copied out';

create table project.visit (
    project_id integer not null references project.project,
    warehouse_id bigint not null,
    local_id bigint not null check (local_id > 0),
    primary key (project_id, warehouse_id),
    unique (project_id, local_id)
);
comment on table project.visit is 'Which stay is which in each project; never copied out';

revoke all on schema project from public;
revoke all on function project.drawn from public;
grant usage on schema project to eds_projects;
grant execute on function project.drawn to eds_projects;
grant select, insert (slug, title, cohort, opinion, opinion_on, ends_on),
    update (
        title, cohort, opinion, opinion_on, ends_on, closed_at, people, visits, chosen_on, chosen_for,
        copy, scope, copied_at
    ) on project.project to eds_projects;
grant select, insert (project_id, warehouse_id, local_id), delete, maintain
    on project.person, project.visit to eds_projects;
grant update (left_at) on project.person to eds_projects;

-- What a project may be given (`projects/tables.yaml`), and nothing else of what studies read.
grant usage on schema omop to eds_projects;
grant select on omop.person, omop.observation_period, omop.visit_occurrence,
    omop.condition_occurrence, omop.drug_exposure, omop.procedure_occurrence, omop.measurement,
    omop.observation, omop.death to eds_projects;
-- Who was forgotten for good, apart from who is only withheld: the number alone.
grant usage on schema core to eds_projects;
grant select (person_id) on core.person to eds_projects;
