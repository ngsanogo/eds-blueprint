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
