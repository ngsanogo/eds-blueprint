-- A project, and the pseudonyms drawn for it. They stay here: the workspace
-- receives the new numbers only (ADR 34).
--
-- pgcrypto is created by prepare() before this file runs, as the server's
-- administrator: the owner of these tables is not one, and could not create it.

create schema project;
comment on schema project is 'Projects and the pseudonyms drawn for them; not part of the warehouse a study reads';

create table project.relation (
    name text primary key,
    -- The column that identifies a row, drawn again into project.alias.
    key_column text not null,
    -- Null when that column is the person's.
    person_column text,
    -- The warehouse's own pseudonym, when the row has one.
    source_column text
);
comment on table project.relation is 'The tables a project may be given, and no others';

insert into project.relation (name, key_column, person_column, source_column) values
    ('person', 'person_id', null, 'person_source_value'),
    ('observation_period', 'observation_period_id', 'person_id', null),
    ('visit_occurrence', 'visit_occurrence_id', 'person_id', 'visit_source_value'),
    ('condition_occurrence', 'condition_occurrence_id', 'person_id', null),
    ('drug_exposure', 'drug_exposure_id', 'person_id', null),
    ('procedure_occurrence', 'procedure_occurrence_id', 'person_id', null),
    ('measurement', 'measurement_id', 'person_id', null),
    ('observation', 'observation_id', 'person_id', null),
    ('death', 'person_id', null, null);

create table project.project (
    project_id bigint generated always as identity primary key,
    slug text not null unique check (slug ~ '^[a-z][a-z0-9-]{0,40}$'),
    title text not null check (char_length(title) between 1 and 200),
    opinion_reference text not null check (opinion_reference ~ '^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$'),
    opinion_on date not null,
    favourable boolean not null,
    ends_on date not null,
    cohort boolean not null,
    -- Set once a non-cohort has been settled, even when it matched nobody.
    settled boolean not null default false,
    year_from integer,
    year_to integer,
    gender_concept_id integer,
    check (ends_on >= opinion_on),
    check (year_from is null or year_from between 1900 and 2100),
    check (year_to is null or year_to between 1900 and 2100),
    check (year_from is null or year_to is null or year_from <= year_to)
);
comment on table project.project is 'A project the committee accepted, and the day it ends';

create table project.scope (
    project_id bigint not null references project.project on delete cascade,
    table_name text not null references project.relation,
    primary key (project_id, table_name)
);

create table project.alias (
    project_id bigint not null references project.project on delete cascade,
    relation text not null,
    warehouse_id bigint not null,
    local_id bigint not null,
    source_value text,
    primary key (project_id, relation, warehouse_id),
    unique (project_id, relation, local_id),
    check (local_id >= 1),
    -- person_id and observation_period_id are integers in OMOP. Each project
    -- numbers its own rows from 1, so one project's size does not fill another's.
    check (relation not in ('person', 'observation_period') or local_id <= 2147483647),
    check (source_value is null or source_value ~ '^[0-9a-f]{32}$')
);
create unique index alias_source on project.alias (project_id, relation, source_value)
    where source_value is not null;
comment on table project.alias is 'Warehouse row to project pseudonym; never copied out';

create table project.member (
    project_id bigint not null references project.project on delete cascade,
    member text not null check (member ~ '^[a-z][a-z0-9-]{0,40}$'),
    until date not null,
    primary key (project_id, member)
);

-- What keeps a project from being extracted, read by the service:
--   PJ001 it is not favourable, or it has ended
--   PJ002 it names nothing that may be copied, or names something that may not
--   PJ003 there is no such project
--   PJ004 the member is not of the project, or stays after it ends

create function project.record(
    wanted text,
    title text,
    opinion text,
    opinion_on date,
    favourable boolean,
    ends_on date,
    cohort boolean,
    year_from integer,
    year_to integer,
    gender integer,
    tables text[]
) returns void
language plpgsql security definer set search_path = pg_catalog, project as $$
declare
    id bigint;
begin
    if not favourable or ends_on < current_date then
        raise exception 'PJ001' using errcode = '42501';
    end if;
    if tables is null or not ('person' = any (tables)) then
        raise exception 'PJ002' using errcode = '22023';
    end if;
    if exists (
        select 1 from unnest(tables) as asked
        where asked not in (select relation.name from project.relation)
    ) then
        raise exception 'PJ002' using errcode = '22023';
    end if;
    insert into project.project (
        slug, title, opinion_reference, opinion_on, favourable, ends_on, cohort,
        year_from, year_to, gender_concept_id
    ) values (
        wanted, title, opinion, opinion_on, favourable, ends_on, cohort,
        year_from, year_to, gender
    ) returning project_id into id;
    insert into project.scope (project_id, table_name)
    select id, asked from unnest(tables) as asked;
end $$;

create function project.admit(wanted text, who text, until date) returns void
language plpgsql security definer set search_path = pg_catalog, project as $$
declare
    opened project.project;
begin
    select * into opened from project.project where slug = wanted;
    if not found then
        raise exception 'PJ003' using errcode = 'P0002';
    end if;
    if not opened.favourable or opened.ends_on < current_date or until > opened.ends_on then
        raise exception 'PJ004' using errcode = '42501';
    end if;
    insert into project.member (project_id, member, until)
    values (opened.project_id, who, until);
end $$;

-- The next number in one project and one table. Not shared: a measurement in
-- one project must not push the next person's key past what an integer holds.
create function project.numbered(opened bigint, rel text) returns bigint
language sql stable security definer set search_path = pg_catalog, project as $$
    select coalesce(max(local_id), 0)
    from project.alias
    where project_id = opened and relation = rel
$$;

create function project.settle(wanted text) returns void
language plpgsql security definer set search_path = pg_catalog, project, public as $$
declare
    opened project.project;
begin
    select * into opened from project.project where slug = wanted;
    if not found then
        raise exception 'PJ003' using errcode = 'P0002';
    end if;
    if not opened.favourable or opened.ends_on < current_date then
        raise exception 'PJ001' using errcode = '42501';
    end if;
    if not exists (select 1 from project.scope where project_id = opened.project_id) then
        raise exception 'PJ002' using errcode = '22023';
    end if;

    -- People first. A cohort may gain some later; another project does not.
    insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
    select opened.project_id, 'person', person.person_id,
           project.numbered(opened.project_id, 'person')
               + row_number() over (order by person.person_id),
           encode(public.gen_random_bytes(16), 'hex')
    from omop.person as person
    where (opened.year_from is null or person.year_of_birth >= opened.year_from)
      and (opened.year_to is null or person.year_of_birth <= opened.year_to)
      and (opened.gender_concept_id is null or person.gender_concept_id = opened.gender_concept_id)
      and not exists (
          select 1 from project.alias as have
          where have.project_id = opened.project_id and have.relation = 'person'
            and have.warehouse_id = person.person_id
      )
      and (opened.cohort or not opened.settled);

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'observation_period'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'observation_period', row.observation_period_id,
               project.numbered(opened.project_id, 'observation_period')
                   + row_number() over (order by row.observation_period_id),
               null
        from omop.observation_period as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'observation_period'
              and have.warehouse_id = row.observation_period_id
        );
    end if;

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'visit_occurrence'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'visit_occurrence', row.visit_occurrence_id,
               project.numbered(opened.project_id, 'visit_occurrence')
                   + row_number() over (order by row.visit_occurrence_id),
               encode(public.gen_random_bytes(16), 'hex')
        from omop.visit_occurrence as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'visit_occurrence'
              and have.warehouse_id = row.visit_occurrence_id
        );
    end if;

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'condition_occurrence'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'condition_occurrence', row.condition_occurrence_id,
               project.numbered(opened.project_id, 'condition_occurrence')
                   + row_number() over (order by row.condition_occurrence_id),
               null
        from omop.condition_occurrence as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'condition_occurrence'
              and have.warehouse_id = row.condition_occurrence_id
        );
    end if;

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'drug_exposure'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'drug_exposure', row.drug_exposure_id,
               project.numbered(opened.project_id, 'drug_exposure')
                   + row_number() over (order by row.drug_exposure_id),
               null
        from omop.drug_exposure as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'drug_exposure'
              and have.warehouse_id = row.drug_exposure_id
        );
    end if;

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'procedure_occurrence'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'procedure_occurrence', row.procedure_occurrence_id,
               project.numbered(opened.project_id, 'procedure_occurrence')
                   + row_number() over (order by row.procedure_occurrence_id),
               null
        from omop.procedure_occurrence as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'procedure_occurrence'
              and have.warehouse_id = row.procedure_occurrence_id
        );
    end if;

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'measurement'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'measurement', row.measurement_id,
               project.numbered(opened.project_id, 'measurement')
                   + row_number() over (order by row.measurement_id),
               null
        from omop.measurement as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'measurement'
              and have.warehouse_id = row.measurement_id
        );
    end if;

    if exists (
        select 1 from project.scope
        where project_id = opened.project_id and table_name = 'observation'
    ) then
        insert into project.alias (project_id, relation, warehouse_id, local_id, source_value)
        select opened.project_id, 'observation', row.observation_id,
               project.numbered(opened.project_id, 'observation')
                   + row_number() over (order by row.observation_id),
               null
        from omop.observation as row
        join project.alias as people
          on people.project_id = opened.project_id and people.relation = 'person'
         and people.warehouse_id = row.person_id
        where not exists (
            select 1 from project.alias as have
            where have.project_id = opened.project_id and have.relation = 'observation'
              and have.warehouse_id = row.observation_id
        );
    end if;

    -- A project that is not a cohort does not take back someone who left the
    -- warehouse. A cohort keeps the pseudonym: the copy simply finds no row
    -- while the person is absent from omop, and the same one when they return.
    if not opened.cohort then
        delete from project.alias
        where project_id = opened.project_id
          and relation = 'person'
          and warehouse_id in (
              select warehouse_id from project.alias
              where project_id = opened.project_id and relation = 'person'
              except
              select person.person_id::bigint from omop.person as person
          );
    end if;
    update project.project set settled = true where project_id = opened.project_id;
end $$;

revoke all on schema project from public;
revoke all on all tables in schema project from public;
grant usage on schema project to eds_projects;
grant execute on function project.record(
    text, text, text, date, boolean, date, boolean, integer, integer, integer, text[]
) to eds_projects;
grant execute on function project.admit(text, text, date) to eds_projects;
grant execute on function project.settle(text) to eds_projects;
revoke all on function project.record(
    text, text, text, date, boolean, date, boolean, integer, integer, integer, text[]
) from public;
revoke all on function project.admit(text, text, date) from public;
revoke all on function project.settle(text) from public;
revoke all on function project.numbered(bigint, text) from public;
grant select on project.project, project.scope, project.alias, project.member, project.relation
    to eds_projects;
-- The copy reads OMOP and nothing of what was deposited beside it.
grant usage on schema omop to eds_projects;
grant select on all tables in schema omop to eds_projects;
