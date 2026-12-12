-- What was deposited, as it was, before it is said in OMOP's terms.
--
-- `core` keeps every row a source deposited, pseudonymised, under the names
-- the data dictionary gives its tables and fields. The tables of `omop` are
-- worked out from it alone (`transforms/`): they can be thrown away and made
-- again, when the site renews its vocabulary or a rule is corrected, without
-- asking a source for anything. A row of `omop` leads back to the row it
-- comes from, and from there to its deposit.

create schema core;
comment on schema core is 'What was deposited, pseudonymised, under the data dictionary''s names';

create table core.deposit (
    deposit_id integer generated always as identity primary key,
    source text not null,
    name text not null,
    -- A source's deposits are loaded in the order they were extracted in.
    extracted_at timestamptz not null,
    loaded_at timestamptz not null default now(),
    unique (source, name)
);

-- The number OMOP knows each pseudonym by, which never changes. Nothing but a
-- pseudonym fits: 16 bytes, not the text an identifier is.
create table core.person (
    person_id integer generated always as identity primary key,
    pseudonym bytea not null unique check (octet_length(pseudonym) = 16)
);
create table core.stay (
    stay_id bigint generated always as identity primary key,
    pseudonym bytea not null unique check (octet_length(pseudonym) = 16)
);
create table core.professional (
    professional_id integer generated always as identity primary key,
    pseudonym bytea not null unique check (octet_length(pseudonym) = 16)
);

-- One numbering for the rows of every table, so that a number names one row.
create sequence core.row_number;

-- In each table below: `patient_id`, `sejour_id` and `prescripteur_rpps` are
-- the numbers given above. A row whose field is its stay also holds the
-- patient of that stay.
create table core.patient (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    date_naissance integer not null,
    sexe text not null,
    code_geographique text,
    date_deces date,
    source_deces text,
    date_recueil date not null
);
comment on column core.patient.date_naissance is 'The year alone: the date stays in the nominative zone';
create table core.sejour (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint not null references core.stay,
    finess text not null,
    type_sejour text not null,
    mode_entree text,
    mode_sortie text,
    date_debut timestamp not null,
    date_fin timestamp
);
create table core.passage (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint not null references core.stay,
    code_unite text not null,
    date_debut timestamp not null,
    date_fin timestamp
);
create table core.diagnostic (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint not null references core.stay,
    code_cim10 text not null,
    type_diagnostic text not null,
    date_recueil date not null
);
create table core.acte (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint not null references core.stay,
    code_ccam text not null,
    date_acte timestamp not null
);
create table core.biologie (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint references core.stay,
    code_loinc text not null,
    comparateur text,
    valeur numeric not null,
    unite text not null,
    borne_inf numeric,
    borne_sup numeric,
    date_prelevement timestamp not null
);
create table core.mesure (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint references core.stay,
    code_loinc text not null,
    valeur numeric not null,
    unite text not null,
    date_mesure timestamp not null
);
create table core.prescription (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint references core.stay,
    code_atc text not null,
    code_ucd text,
    voie text,
    prescripteur_rpps integer references core.professional,
    date_prescription date not null,
    date_debut date not null,
    date_fin date
);
create table core.administration (
    row_id bigint primary key default nextval('core.row_number'),
    deposit_id integer not null references core.deposit,
    patient_id integer not null references core.person,
    sejour_id bigint references core.stay,
    code_atc text not null,
    code_ucd text,
    voie text,
    quantite numeric,
    unite text,
    date_debut timestamp not null,
    date_fin timestamp
);

create index patient_person on core.patient (patient_id);
create index sejour_person on core.sejour (patient_id);
create index sejour_stay on core.sejour (sejour_id);
create index passage_person on core.passage (patient_id);
create index diagnostic_person on core.diagnostic (patient_id);
create index acte_person on core.acte (patient_id);
create index biologie_person on core.biologie (patient_id);
create index mesure_person on core.mesure (patient_id);
create index prescription_person on core.prescription (patient_id);
create index administration_person on core.administration (patient_id);

-- Two accounts, which the nominative zone's database does not know. The one
-- that loads writes both schemas; it reads the vocabulary and does not change
-- it. The one that reads has OMOP alone, and changes nothing.
do $$
begin
    if not exists (select from pg_roles where rolname = 'eds_loading') then
        create role eds_loading nologin;
    end if;
    if not exists (select from pg_roles where rolname = 'eds_reading') then
        create role eds_reading nologin;
    end if;
end
$$;

grant usage on schema core, omop to eds_loading;
grant select, insert, update, delete on all tables in schema core, omop to eds_loading;
grant usage on all sequences in schema core, omop to eds_loading;
revoke insert, update, delete on
    omop.concept, omop.vocabulary, omop.domain, omop.concept_class, omop.concept_relationship,
    omop.relationship, omop.concept_synonym, omop.concept_ancestor, omop.source_to_concept_map,
    omop.drug_strength
    from eds_loading;
-- What was loaded, and when, is never taken back.
revoke delete on core.deposit from eds_loading;

grant usage on schema omop to eds_reading;
grant select on all tables in schema omop to eds_reading;
