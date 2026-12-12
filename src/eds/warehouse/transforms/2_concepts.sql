-- What each code of the people of `touched` means in OMOP's vocabulary.
--
-- The product writes no concept's number: the vocabulary the site loaded gives
-- them all, by code where OMOP holds the classification, by name where a list
-- is the dictionary's own. For a code it says nothing of, the concept is 0,
-- which OMOP reads as "no matching concept", and the code stays beside it.

-- What a code may be: the vocabularies that hold it and the domains its
-- concepts belong to. A code without a concept goes where `usual` says.
create temp table domain_of (kind text, domain_id text, usual boolean) on commit drop;
insert into domain_of values
    -- A diagnosis code may also state a circumstance, which OMOP calls an observation.
    ('CIM10', 'Condition', true),
    ('CIM10', 'Observation', false),
    ('CCAM', 'Procedure', true),
    ('LOINC', 'Measurement', true),
    ('ATC', 'Drug', true),
    ('UCUM', 'Unit', true),
    ('eds:sexe', 'Gender', true),
    ('eds:type-sejour', 'Visit', true),
    ('eds:mode-entree', 'Visit', true),
    ('eds:mode-sortie', 'Visit', true),
    ('eds:type-diagnostic', 'Condition Status', true),
    ('eds:comparateur', 'Meas Value Operator', true),
    ('eds:voie', 'Route', true),
    ('eds:source-deces', 'Type Concept', true),
    ('eds:recorded', 'Type Concept', true);

-- The values of the dictionary's lists that OHDSI's documentation names. A
-- site gives the others, and corrects these, in `source_to_concept_map`, under
-- the same `eds:` names.
create temp table named (kind text, value text, concept_name text) on commit drop;
insert into named values
    ('eds:sexe', 'h', 'MALE'),
    ('eds:sexe', 'f', 'FEMALE'),
    ('eds:type-sejour', 'hospitalisation', 'Inpatient Visit'),
    -- OMOP keeps "inpatient" for what lasts more than a day.
    ('eds:type-sejour', 'hospitalisation-partielle', 'Outpatient Visit'),
    ('eds:type-sejour', 'urgences', 'Emergency Room Visit'),
    ('eds:type-sejour', 'consultation', 'Outpatient Visit'),
    ('eds:comparateur', '<', '<'),
    ('eds:comparateur', '<=', '<='),
    ('eds:comparateur', '>=', '>='),
    ('eds:comparateur', '>', '>'),
    ('eds:source-deces', 'insee', 'Government report'),
    ('eds:source-deces', 'cepidc', 'Death Certificate'),
    ('eds:source-deces', 'sih', 'EHR'),
    -- How each table's rows were recorded. Diagnoses and acts are those of the
    -- PMSI, which a hospital codes for its funding.
    ('eds:recorded', 'sejour', 'EHR encounter record'),
    ('eds:recorded', 'passage', 'EHR encounter record'),
    ('eds:recorded', 'diagnostic', 'EHR billing record'),
    ('eds:recorded', 'acte', 'EHR billing record'),
    ('eds:recorded', 'biologie', 'Lab'),
    ('eds:recorded', 'mesure', 'EHR physical examination'),
    ('eds:recorded', 'prescription', 'EHR prescription'),
    ('eds:recorded', 'administration', 'EHR administration record'),
    ('eds:recorded', 'periode', 'Standard algorithm from EHR');

create temp table code on commit drop as
select 'CIM10' as kind, code_cim10 as value
from core.diagnostic join touched on patient_id = person_id
union
select 'eds:type-diagnostic', type_diagnostic
from core.diagnostic join touched on patient_id = person_id
union
select 'CCAM', code_ccam from core.acte join touched on patient_id = person_id
union
select 'LOINC', code_loinc from core.biologie join touched on patient_id = person_id
union
select 'LOINC', code_loinc from core.mesure join touched on patient_id = person_id
union
select 'UCUM', unite from core.biologie join touched on patient_id = person_id
union
select 'UCUM', unite from core.mesure join touched on patient_id = person_id
union
select 'ATC', code_atc from core.prescription join touched on patient_id = person_id
union
select 'ATC', code_atc from core.administration join touched on patient_id = person_id
union
select 'eds:voie', voie from core.prescription join touched on patient_id = person_id
where voie is not null
union
select 'eds:voie', voie from core.administration join touched on patient_id = person_id
where voie is not null
union
select 'eds:mode-entree', mode_entree from core.sejour join touched on patient_id = person_id
where mode_entree is not null
union
select 'eds:mode-sortie', mode_sortie from core.sejour join touched on patient_id = person_id
where mode_sortie is not null
union
select kind, value from named
union
select 'eds:sexe', 'i';

-- How OMOP writes each code, the closest way first.
create temp table written on commit drop as
select code.kind, code.value, way.vocabulary_id, way.concept_code, way.preference
from code
cross join lateral (
    values
        ('CIM10', 'CIM10', regexp_replace(code.value, '^(...)(.+)$', '\1.\2'), 1),
        ('CIM10', 'ICD10', regexp_replace(code.value, '^(...)(.+)$', '\1.\2'), 2),
        -- Without the extension the ATIH adds after a plus sign.
        ('CIM10', 'CIM10', regexp_replace(split_part(code.value, '+', 1), '^(...)(.+)$', '\1.\2'), 3),
        ('CIM10', 'ICD10', regexp_replace(split_part(code.value, '+', 1), '^(...)(.+)$', '\1.\2'), 4),
        -- Without the documentary extension.
        ('CCAM', 'CCAM', split_part(code.value, '-', 1), 1),
        ('LOINC', 'LOINC', code.value, 1),
        ('ATC', 'ATC', code.value, 1),
        ('UCUM', 'UCUM', code.value, 1)
) as way (kind, vocabulary_id, concept_code, preference)
where way.kind = code.kind;

create temp table held on commit drop as
select distinct on (written.kind, written.value)
    written.kind, written.value, concept.concept_id, concept.domain_id,
    concept.standard_concept is not distinct from 'S' and concept.invalid_reason is null
        as standard
from written
join omop.concept on concept.concept_code = written.concept_code
    and concept.vocabulary_id = written.vocabulary_id
order by written.kind, written.value, written.preference, concept.invalid_reason nulls first,
    concept.concept_id;

-- What the site says first, of codes written as a deposit writes them; then the code itself when it is a standard
-- concept; then what the vocabulary maps it to; then, for a list, its name.
create temp table target on commit drop as
with said as (
    select code.kind, code.value, map.target_concept_id as concept_id
    from code
    join omop.source_to_concept_map as map on map.source_code = code.value
        and map.source_vocabulary_id = code.kind and map.invalid_reason is null
),
found as (
    select kind, value, concept_id from held where standard
    union
    select held.kind, held.value, mapped.concept_id_2
    from held
    join omop.concept_relationship as mapped on mapped.concept_id_1 = held.concept_id
        and mapped.relationship_id = 'Maps to' and mapped.invalid_reason is null
    where not held.standard
    union
    select named.kind, named.value, min(concept.concept_id)
    from named
    join domain_of on domain_of.kind = named.kind
    join omop.concept on concept.concept_name = named.concept_name
        and concept.domain_id = domain_of.domain_id and concept.standard_concept = 'S'
        and concept.invalid_reason is null
    group by named.kind, named.value
)
select distinct candidate.kind, candidate.value, concept.concept_id, concept.domain_id
from (
    select * from said
    union all
    select * from found
    where not exists (select from said where (said.kind, said.value) = (found.kind, found.value))
) as candidate
join omop.concept on concept.concept_id = candidate.concept_id
    and concept.standard_concept = 'S' and concept.invalid_reason is null
join domain_of on domain_of.kind = candidate.kind and domain_of.domain_id = concept.domain_id;

-- Each code at least once. A code of a classification that has several meanings
-- gives a row for each, as OMOP asks: `rank` tells them apart. A unit or a
-- value of a list is one field of a row, and has its first meaning alone.
create temp table meaning on commit drop as
select * from (
    select
        code.kind, code.value, coalesce(target.concept_id, 0) as concept_id,
        coalesce(target.domain_id, domain_of.domain_id) as domain_id,
        coalesce(held.concept_id, 0) as source_concept_id,
        row_number() over (
            partition by code.kind, code.value order by target.domain_id, target.concept_id
        ) - 1 as rank
    from code
    join domain_of on domain_of.kind = code.kind and domain_of.usual
    left join target on target.kind = code.kind and target.value = code.value
    left join held on held.kind = code.kind and held.value = code.value
) as every
where rank < case when kind in ('CIM10', 'CCAM', 'LOINC', 'ATC') then 100 else 1 end;

analyze meaning;
