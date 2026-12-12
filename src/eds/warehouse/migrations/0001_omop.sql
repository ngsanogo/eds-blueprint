-- The OMOP Common Data Model, version 5.4: every table and every field of it.
--
-- Adapted from OHDSI's definition for PostgreSQL (OMOPCDM_postgresql_5.4_ddl.sql,
-- https://github.com/OHDSI/CommonDataModel, commit b90ae94), under the Apache
-- License 2.0, whose text is in `LICENSES/Apache-2.0.txt`. What was changed:
--
--   - the schema is named `omop`, and the keys are declared with their tables;
--   - the numbers of events are `bigint`: a large hospital has more than
--     two billion results;
--   - the fields that could name someone, or hold free text, exist and stay
--     empty (`left_empty`): no tool misses them, and nothing can be put there.
--     So do the two tables of notes;
--   - where a person, a visit and a provider keep their number at the source,
--     only a pseudonym of 32 hexadecimal characters is taken.
--
-- No key refers to a concept: a site renews its vocabulary whole, twice a year,
-- and the product brings none.

create schema omop;
comment on schema omop is 'OMOP Common Data Model 5.4, pseudonymised data only';

create table omop.person (
    person_id integer primary key,
    gender_concept_id integer not null,
    year_of_birth integer not null,
    month_of_birth integer,
    day_of_birth integer,
    birth_datetime timestamp,
    race_concept_id integer not null,
    ethnicity_concept_id integer not null,
    location_id integer,
    provider_id integer,
    care_site_id integer,
    person_source_value varchar(50) not null unique check (person_source_value ~ '^[0-9a-f]{32}$'),
    gender_source_value varchar(50),
    gender_source_concept_id integer,
    race_source_value varchar(50),
    race_source_concept_id integer,
    ethnicity_source_value varchar(50),
    ethnicity_source_concept_id integer,
    constraint left_empty check (num_nonnulls(month_of_birth, day_of_birth, birth_datetime) = 0)
);
create table omop.observation_period (
    observation_period_id integer primary key,
    person_id integer not null references omop.person,
    observation_period_start_date date not null,
    observation_period_end_date date not null,
    period_type_concept_id integer not null
);
create table omop.visit_occurrence (
    visit_occurrence_id bigint primary key,
    person_id integer not null references omop.person,
    visit_concept_id integer not null,
    visit_start_date date not null,
    visit_start_datetime timestamp,
    visit_end_date date not null,
    visit_end_datetime timestamp,
    visit_type_concept_id integer not null,
    provider_id integer,
    care_site_id integer,
    visit_source_value varchar(50) not null unique check (visit_source_value ~ '^[0-9a-f]{32}$'),
    visit_source_concept_id integer,
    admitted_from_concept_id integer,
    admitted_from_source_value varchar(50),
    discharged_to_concept_id integer,
    discharged_to_source_value varchar(50),
    preceding_visit_occurrence_id bigint
);
create table omop.visit_detail (
    visit_detail_id bigint primary key,
    person_id integer not null references omop.person,
    visit_detail_concept_id integer not null,
    visit_detail_start_date date not null,
    visit_detail_start_datetime timestamp,
    visit_detail_end_date date not null,
    visit_detail_end_datetime timestamp,
    visit_detail_type_concept_id integer not null,
    provider_id integer,
    care_site_id integer,
    visit_detail_source_value varchar(50),
    visit_detail_source_concept_id integer,
    admitted_from_concept_id integer,
    admitted_from_source_value varchar(50),
    discharged_to_source_value varchar(50),
    discharged_to_concept_id integer,
    preceding_visit_detail_id bigint,
    parent_visit_detail_id bigint,
    visit_occurrence_id bigint not null
);
create table omop.condition_occurrence (
    condition_occurrence_id bigint primary key,
    person_id integer not null references omop.person,
    condition_concept_id integer not null,
    condition_start_date date not null,
    condition_start_datetime timestamp,
    condition_end_date date,
    condition_end_datetime timestamp,
    condition_type_concept_id integer not null,
    condition_status_concept_id integer,
    stop_reason varchar(20),
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    condition_source_value varchar(50),
    condition_source_concept_id integer,
    condition_status_source_value varchar(50),
    constraint left_empty check (num_nonnulls(stop_reason) = 0)
);
create table omop.drug_exposure (
    drug_exposure_id bigint primary key,
    person_id integer not null references omop.person,
    drug_concept_id integer not null,
    drug_exposure_start_date date not null,
    drug_exposure_start_datetime timestamp,
    drug_exposure_end_date date not null,
    drug_exposure_end_datetime timestamp,
    verbatim_end_date date,
    drug_type_concept_id integer not null,
    stop_reason varchar(20),
    refills integer,
    quantity numeric,
    days_supply integer,
    sig text,
    route_concept_id integer,
    lot_number varchar(50),
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    drug_source_value varchar(50),
    drug_source_concept_id integer,
    route_source_value varchar(50),
    dose_unit_source_value varchar(50),
    constraint left_empty check (num_nonnulls(stop_reason, sig, lot_number) = 0)
);
create table omop.procedure_occurrence (
    procedure_occurrence_id bigint primary key,
    person_id integer not null references omop.person,
    procedure_concept_id integer not null,
    procedure_date date not null,
    procedure_datetime timestamp,
    procedure_end_date date,
    procedure_end_datetime timestamp,
    procedure_type_concept_id integer not null,
    modifier_concept_id integer,
    quantity integer,
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    procedure_source_value varchar(50),
    procedure_source_concept_id integer,
    modifier_source_value varchar(50)
);
create table omop.device_exposure (
    device_exposure_id bigint primary key,
    person_id integer not null references omop.person,
    device_concept_id integer not null,
    device_exposure_start_date date not null,
    device_exposure_start_datetime timestamp,
    device_exposure_end_date date,
    device_exposure_end_datetime timestamp,
    device_type_concept_id integer not null,
    unique_device_id varchar(255),
    production_id varchar(255),
    quantity integer,
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    device_source_value varchar(50),
    device_source_concept_id integer,
    unit_concept_id integer,
    unit_source_value varchar(50),
    unit_source_concept_id integer,
    constraint left_empty check (num_nonnulls(unique_device_id, production_id) = 0)
);
create table omop.measurement (
    measurement_id bigint primary key,
    person_id integer not null references omop.person,
    measurement_concept_id integer not null,
    measurement_date date not null,
    measurement_datetime timestamp,
    measurement_time varchar(10),
    measurement_type_concept_id integer not null,
    operator_concept_id integer,
    value_as_number numeric,
    value_as_concept_id integer,
    unit_concept_id integer,
    range_low numeric,
    range_high numeric,
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    measurement_source_value varchar(50),
    measurement_source_concept_id integer,
    unit_source_value varchar(50),
    unit_source_concept_id integer,
    value_source_value varchar(50),
    measurement_event_id bigint,
    meas_event_field_concept_id integer
);
create table omop.observation (
    observation_id bigint primary key,
    person_id integer not null references omop.person,
    observation_concept_id integer not null,
    observation_date date not null,
    observation_datetime timestamp,
    observation_type_concept_id integer not null,
    value_as_number numeric,
    value_as_string varchar(60),
    value_as_concept_id integer,
    qualifier_concept_id integer,
    unit_concept_id integer,
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    observation_source_value varchar(50),
    observation_source_concept_id integer,
    unit_source_value varchar(50),
    qualifier_source_value varchar(50),
    value_source_value varchar(50),
    observation_event_id bigint,
    obs_event_field_concept_id integer,
    constraint left_empty check (num_nonnulls(value_as_string) = 0)
);
create table omop.death (
    person_id integer primary key references omop.person,
    death_date date not null,
    death_datetime timestamp,
    death_type_concept_id integer,
    cause_concept_id integer,
    cause_source_value varchar(50),
    cause_source_concept_id integer
);
create table omop.note (
    note_id bigint primary key,
    person_id integer not null references omop.person,
    note_date date not null,
    note_datetime timestamp,
    note_type_concept_id integer not null,
    note_class_concept_id integer not null,
    note_title varchar(250),
    note_text text not null,
    encoding_concept_id integer not null,
    language_concept_id integer not null,
    provider_id integer,
    visit_occurrence_id bigint,
    visit_detail_id bigint,
    note_source_value varchar(50),
    note_event_id bigint,
    note_event_field_concept_id integer,
    constraint left_empty check (false)
);
create table omop.note_nlp (
    note_nlp_id bigint primary key,
    note_id bigint not null,
    section_concept_id integer,
    snippet varchar(250),
    "offset" varchar(50),
    lexical_variant varchar(250) not null,
    note_nlp_concept_id integer,
    note_nlp_source_concept_id integer,
    nlp_system varchar(250),
    nlp_date date not null,
    nlp_datetime timestamp,
    term_exists varchar(1),
    term_temporal varchar(50),
    term_modifiers varchar(2000),
    constraint left_empty check (false)
);
create table omop.specimen (
    specimen_id bigint primary key,
    person_id integer not null references omop.person,
    specimen_concept_id integer not null,
    specimen_type_concept_id integer not null,
    specimen_date date not null,
    specimen_datetime timestamp,
    quantity numeric,
    unit_concept_id integer,
    anatomic_site_concept_id integer,
    disease_status_concept_id integer,
    specimen_source_id varchar(50),
    specimen_source_value varchar(50),
    unit_source_value varchar(50),
    anatomic_site_source_value varchar(50),
    disease_status_source_value varchar(50),
    constraint left_empty check (num_nonnulls(specimen_source_id) = 0)
);
create table omop.fact_relationship (
    domain_concept_id_1 integer not null,
    fact_id_1 bigint not null,
    domain_concept_id_2 integer not null,
    fact_id_2 bigint not null,
    relationship_concept_id integer not null
);
create table omop.location (
    location_id integer generated always as identity primary key,
    address_1 varchar(50),
    address_2 varchar(50),
    city varchar(50),
    state varchar(2),
    zip varchar(9),
    county varchar(20),
    location_source_value varchar(50),
    country_concept_id integer,
    country_source_value varchar(80),
    latitude numeric,
    longitude numeric,
    constraint left_empty check (num_nonnulls(address_1, address_2, city, zip, county, latitude, longitude) = 0)
);
create table omop.care_site (
    care_site_id integer generated always as identity primary key,
    care_site_name varchar(255),
    place_of_service_concept_id integer,
    location_id integer,
    care_site_source_value varchar(50),
    place_of_service_source_value varchar(50)
);
create table omop.provider (
    provider_id integer primary key,
    provider_name varchar(255),
    npi varchar(20),
    dea varchar(20),
    specialty_concept_id integer,
    care_site_id integer,
    year_of_birth integer,
    gender_concept_id integer,
    provider_source_value varchar(50) not null unique check (provider_source_value ~ '^[0-9a-f]{32}$'),
    specialty_source_value varchar(50),
    specialty_source_concept_id integer,
    gender_source_value varchar(50),
    gender_source_concept_id integer,
    constraint left_empty check (num_nonnulls(provider_name, npi, dea, year_of_birth) = 0)
);
create table omop.payer_plan_period (
    payer_plan_period_id integer primary key,
    person_id integer not null references omop.person,
    payer_plan_period_start_date date not null,
    payer_plan_period_end_date date not null,
    payer_concept_id integer,
    payer_source_value varchar(50),
    payer_source_concept_id integer,
    plan_concept_id integer,
    plan_source_value varchar(50),
    plan_source_concept_id integer,
    sponsor_concept_id integer,
    sponsor_source_value varchar(50),
    sponsor_source_concept_id integer,
    family_source_value varchar(50),
    stop_reason_concept_id integer,
    stop_reason_source_value varchar(50),
    stop_reason_source_concept_id integer,
    constraint left_empty check (num_nonnulls(family_source_value) = 0)
);
create table omop.cost (
    cost_id bigint primary key,
    cost_event_id bigint not null,
    cost_domain_id varchar(20) not null,
    cost_type_concept_id integer not null,
    currency_concept_id integer,
    total_charge numeric,
    total_cost numeric,
    total_paid numeric,
    paid_by_payer numeric,
    paid_by_patient numeric,
    paid_patient_copay numeric,
    paid_patient_coinsurance numeric,
    paid_patient_deductible numeric,
    paid_by_primary numeric,
    paid_ingredient_cost numeric,
    paid_dispensing_fee numeric,
    payer_plan_period_id integer,
    amount_allowed numeric,
    revenue_code_concept_id integer,
    revenue_code_source_value varchar(50),
    drg_concept_id integer,
    drg_source_value varchar(3)
);
create table omop.drug_era (
    drug_era_id bigint primary key,
    person_id integer not null references omop.person,
    drug_concept_id integer not null,
    drug_era_start_date date not null,
    drug_era_end_date date not null,
    drug_exposure_count integer,
    gap_days integer
);
create table omop.dose_era (
    dose_era_id bigint primary key,
    person_id integer not null references omop.person,
    drug_concept_id integer not null,
    unit_concept_id integer not null,
    dose_value numeric not null,
    dose_era_start_date date not null,
    dose_era_end_date date not null
);
create table omop.condition_era (
    condition_era_id bigint primary key,
    person_id integer not null references omop.person,
    condition_concept_id integer not null,
    condition_era_start_date date not null,
    condition_era_end_date date not null,
    condition_occurrence_count integer
);
create table omop.episode (
    episode_id bigint primary key,
    person_id integer not null references omop.person,
    episode_concept_id integer not null,
    episode_start_date date not null,
    episode_start_datetime timestamp,
    episode_end_date date,
    episode_end_datetime timestamp,
    episode_parent_id bigint,
    episode_number integer,
    episode_object_concept_id integer not null,
    episode_type_concept_id integer not null,
    episode_source_value varchar(50),
    episode_source_concept_id integer
);
create table omop.episode_event (
    episode_id bigint not null,
    event_id bigint not null,
    episode_event_field_concept_id integer not null
);
create table omop.metadata (
    metadata_id integer primary key,
    metadata_concept_id integer not null,
    metadata_type_concept_id integer not null,
    name varchar(250) not null,
    value_as_string varchar(250),
    value_as_concept_id integer,
    value_as_number numeric,
    metadata_date date,
    metadata_datetime timestamp
);
create table omop.cdm_source (
    cdm_source_name varchar(255) not null,
    cdm_source_abbreviation varchar(25) not null,
    cdm_holder varchar(255) not null,
    source_description text,
    source_documentation_reference varchar(255),
    cdm_etl_reference varchar(255),
    source_release_date date not null,
    cdm_release_date date not null,
    cdm_version varchar(10),
    cdm_version_concept_id integer not null,
    vocabulary_version varchar(20) not null
);
create table omop.concept (
    concept_id integer primary key,
    concept_name varchar(255) not null,
    domain_id varchar(20) not null,
    vocabulary_id varchar(20) not null,
    concept_class_id varchar(20) not null,
    standard_concept varchar(1),
    concept_code varchar(50) not null,
    valid_start_date date not null,
    valid_end_date date not null,
    invalid_reason varchar(1)
);
create table omop.vocabulary (
    vocabulary_id varchar(20) primary key,
    vocabulary_name varchar(255) not null,
    vocabulary_reference varchar(255),
    vocabulary_version varchar(255),
    vocabulary_concept_id integer not null
);
create table omop.domain (
    domain_id varchar(20) primary key,
    domain_name varchar(255) not null,
    domain_concept_id integer not null
);
create table omop.concept_class (
    concept_class_id varchar(20) primary key,
    concept_class_name varchar(255) not null,
    concept_class_concept_id integer not null
);
create table omop.concept_relationship (
    concept_id_1 integer not null,
    concept_id_2 integer not null,
    relationship_id varchar(20) not null,
    valid_start_date date not null,
    valid_end_date date not null,
    invalid_reason varchar(1)
);
create table omop.relationship (
    relationship_id varchar(20) primary key,
    relationship_name varchar(255) not null,
    is_hierarchical varchar(1) not null,
    defines_ancestry varchar(1) not null,
    reverse_relationship_id varchar(20) not null,
    relationship_concept_id integer not null
);
create table omop.concept_synonym (
    concept_id integer not null,
    concept_synonym_name varchar(1000) not null,
    language_concept_id integer not null
);
create table omop.concept_ancestor (
    ancestor_concept_id integer not null,
    descendant_concept_id integer not null,
    min_levels_of_separation integer not null,
    max_levels_of_separation integer not null
);
create table omop.source_to_concept_map (
    source_code varchar(50) not null,
    source_concept_id integer not null,
    source_vocabulary_id varchar(20) not null,
    source_code_description varchar(255),
    target_concept_id integer not null,
    target_vocabulary_id varchar(20) not null,
    valid_start_date date not null,
    valid_end_date date not null,
    invalid_reason varchar(1)
);
create table omop.drug_strength (
    drug_concept_id integer not null,
    ingredient_concept_id integer not null,
    amount_value numeric,
    amount_unit_concept_id integer,
    numerator_value numeric,
    numerator_unit_concept_id integer,
    denominator_value numeric,
    denominator_unit_concept_id integer,
    box_size integer,
    valid_start_date date not null,
    valid_end_date date not null,
    invalid_reason varchar(1)
);
create table omop.cohort (
    cohort_definition_id integer not null,
    subject_id integer not null,
    cohort_start_date date not null,
    cohort_end_date date not null
);
create table omop.cohort_definition (
    cohort_definition_id integer not null,
    cohort_definition_name varchar(255) not null,
    cohort_definition_description text,
    definition_type_concept_id integer not null,
    cohort_definition_syntax text,
    subject_concept_id integer not null,
    cohort_initiation_date date
);

-- How the rows of a person, or of a visit, are found.
create index observation_period_person on omop.observation_period (person_id);
create index visit_occurrence_person on omop.visit_occurrence (person_id);
create index visit_detail_person on omop.visit_detail (person_id);
create index visit_detail_visit on omop.visit_detail (visit_occurrence_id);
create index condition_occurrence_person on omop.condition_occurrence (person_id);
create index condition_occurrence_concept on omop.condition_occurrence (condition_concept_id);
create index condition_occurrence_visit on omop.condition_occurrence (visit_occurrence_id);
create index drug_exposure_person on omop.drug_exposure (person_id);
create index drug_exposure_concept on omop.drug_exposure (drug_concept_id);
create index drug_exposure_visit on omop.drug_exposure (visit_occurrence_id);
create index procedure_occurrence_person on omop.procedure_occurrence (person_id);
create index procedure_occurrence_concept on omop.procedure_occurrence (procedure_concept_id);
create index procedure_occurrence_visit on omop.procedure_occurrence (visit_occurrence_id);
create index measurement_person on omop.measurement (person_id);
create index measurement_concept on omop.measurement (measurement_concept_id);
create index measurement_visit on omop.measurement (visit_occurrence_id);
create index observation_person on omop.observation (person_id);
create index observation_concept on omop.observation (observation_concept_id);
create index observation_visit on omop.observation (visit_occurrence_id);

-- How a concept is found: by its code in its vocabulary, or by its name.
create index concept_code on omop.concept (concept_code, vocabulary_id);
create index concept_name on omop.concept (concept_name, domain_id);
create index concept_relationship_from on omop.concept_relationship (concept_id_1, relationship_id);
create index concept_ancestor_from on omop.concept_ancestor (ancestor_concept_id);
create index concept_ancestor_to on omop.concept_ancestor (descendant_concept_id);
create index source_to_concept_map_code
    on omop.source_to_concept_map (source_code, source_vocabulary_id);
