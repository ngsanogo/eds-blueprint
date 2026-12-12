-- From `core` to `omop`: everything known of the people of `touched`, again.
--
-- The number of an event is that of its row in `core` times a hundred, plus
-- the rank of its meaning: whoever doubts a row finds where it comes from.

delete from omop.observation_period using touched
where observation_period.person_id = touched.person_id;
delete from omop.death using touched where death.person_id = touched.person_id;
delete from omop.observation using touched where observation.person_id = touched.person_id;
delete from omop.measurement using touched where measurement.person_id = touched.person_id;
delete from omop.drug_exposure using touched where drug_exposure.person_id = touched.person_id;
delete from omop.procedure_occurrence using touched
where procedure_occurrence.person_id = touched.person_id;
delete from omop.condition_occurrence using touched
where condition_occurrence.person_id = touched.person_id;
delete from omop.visit_detail using touched where visit_detail.person_id = touched.person_id;
delete from omop.visit_occurrence using touched
where visit_occurrence.person_id = touched.person_id;

-- Whoever has the use of their data restricted stays in `core`, and has no row here.
create temp table shown on commit drop as
select touched.person_id
from touched join core.person using (person_id)
where not exists (select from core.withheld where withheld.pseudonym = person.pseudonym);
analyze shown;

delete from omop.person using touched
where person.person_id = touched.person_id
    and not exists (select from shown where shown.person_id = touched.person_id);

-- The latest word of each source on each person: the identity checked last.
create temp table known on commit drop as
select distinct on (patient.patient_id) patient.*
from core.patient
join shown on shown.person_id = patient.patient_id
join core.deposit using (deposit_id)
order by patient.patient_id, patient.date_recueil desc, deposit.extracted_at desc, patient.row_id;

-- Two systems may speak of one stay: the latest extraction is right.
create temp table visit on commit drop as
select distinct on (sejour.sejour_id)
    sejour.*, meaning.concept_id, deposit.extracted_at::date as extracted_on
from core.sejour
join shown on shown.person_id = sejour.patient_id
join core.deposit using (deposit_id)
join meaning on meaning.kind = 'eds:type-sejour' and meaning.value = sejour.type_sejour
order by sejour.sejour_id, deposit.extracted_at desc, sejour.row_id;

create temp table ward on commit drop as
select passage.*, visit.finess || ':' || passage.code_unite as care_site, visit.concept_id,
    visit.date_debut as visit_began, visit.date_fin as visit_ended, visit.extracted_on
from core.passage
join visit on visit.sejour_id = passage.sejour_id;

analyze known, visit, ward;

insert into omop.location (location_source_value)
select distinct code_geographique from known
where code_geographique is not null
    and not exists (select from omop.location where location_source_value = code_geographique);

insert into omop.care_site (care_site_source_value)
select site from (select finess as site from visit union select care_site from ward) as sites
where not exists (select from omop.care_site where care_site_source_value = site);

insert into omop.provider (provider_id, provider_source_value)
select professional_id, encode(pseudonym, 'hex') from core.professional
where not exists (select from omop.provider where provider_id = professional_id);

insert into omop.person (
    person_id, gender_concept_id, year_of_birth, race_concept_id, ethnicity_concept_id,
    location_id, person_source_value, gender_source_value
)
select
    known.patient_id, meaning.concept_id, known.date_naissance, 0, 0, location.location_id,
    encode(person.pseudonym, 'hex'), known.sexe
from known
join core.person on person.person_id = known.patient_id
join meaning on meaning.kind = 'eds:sexe' and meaning.value = known.sexe
left join omop.location on location.location_source_value = known.code_geographique
on conflict (person_id) do update set
    gender_concept_id = excluded.gender_concept_id,
    year_of_birth = excluded.year_of_birth,
    location_id = excluded.location_id,
    gender_source_value = excluded.gender_source_value;

insert into omop.death (person_id, death_date, death_type_concept_id)
select distinct on (patient.patient_id) patient.patient_id, patient.date_deces, meaning.concept_id
from core.patient
join shown on shown.person_id = patient.patient_id
join core.deposit using (deposit_id)
join meaning on meaning.kind = 'eds:source-deces' and meaning.value = patient.source_deces
where patient.date_deces is not null
order by patient.patient_id, patient.date_recueil desc, deposit.extracted_at desc, patient.row_id;

insert into omop.visit_occurrence (
    visit_occurrence_id, person_id, visit_concept_id, visit_start_date, visit_start_datetime,
    visit_end_date, visit_end_datetime, visit_type_concept_id, care_site_id, visit_source_value,
    admitted_from_concept_id, admitted_from_source_value, discharged_to_concept_id,
    discharged_to_source_value, preceding_visit_occurrence_id
)
select
    visit.sejour_id, visit.patient_id, visit.concept_id, visit.date_debut::date, visit.date_debut,
    -- OMOP wants an end. A patient still in hospital has that of the extraction, and no hour.
    coalesce(
        visit.date_fin::date,
        case
            when visit.type_sejour = 'hospitalisation'
                then greatest(visit.extracted_on, visit.date_debut::date)
            else visit.date_debut::date
        end
    ),
    visit.date_fin, recorded.concept_id, care_site.care_site_id, encode(stay.pseudonym, 'hex'),
    came.concept_id, visit.mode_entree, went.concept_id, visit.mode_sortie,
    lag(visit.sejour_id) over (
        partition by visit.patient_id order by visit.date_debut, visit.sejour_id
    )
from visit
join core.stay on stay.stay_id = visit.sejour_id
join omop.care_site on care_site.care_site_source_value = visit.finess
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = 'sejour'
left join meaning as came on came.kind = 'eds:mode-entree' and came.value = visit.mode_entree
left join meaning as went on went.kind = 'eds:mode-sortie' and went.value = visit.mode_sortie;

insert into omop.visit_detail (
    visit_detail_id, person_id, visit_detail_concept_id, visit_detail_start_date,
    visit_detail_start_datetime, visit_detail_end_date, visit_detail_end_datetime,
    visit_detail_type_concept_id, care_site_id, visit_detail_source_value,
    preceding_visit_detail_id, visit_occurrence_id
)
select
    ward.row_id * 100, ward.patient_id, ward.concept_id, ward.date_debut::date, ward.date_debut,
    coalesce(
        ward.date_fin::date,
        greatest(coalesce(ward.visit_ended::date, ward.extracted_on), ward.date_debut::date)
    ),
    ward.date_fin, recorded.concept_id, care_site.care_site_id, ward.code_unite,
    lag(ward.row_id * 100) over (
        partition by ward.sejour_id order by ward.date_debut, ward.row_id
    ),
    ward.sejour_id
from ward
join omop.care_site on care_site.care_site_source_value = ward.care_site
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = 'passage';

insert into omop.condition_occurrence (
    condition_occurrence_id, person_id, condition_concept_id, condition_start_date,
    condition_type_concept_id, condition_status_concept_id, visit_occurrence_id,
    condition_source_value, condition_source_concept_id, condition_status_source_value
)
select
    diagnostic.row_id * 100 + meaning.rank, diagnostic.patient_id, meaning.concept_id,
    diagnostic.date_recueil, recorded.concept_id, status.concept_id, diagnostic.sejour_id,
    diagnostic.code_cim10, meaning.source_concept_id, diagnostic.type_diagnostic
from core.diagnostic
join shown on shown.person_id = diagnostic.patient_id
join meaning on meaning.kind = 'CIM10' and meaning.value = diagnostic.code_cim10
    and meaning.domain_id = 'Condition'
join meaning as status on status.kind = 'eds:type-diagnostic'
    and status.value = diagnostic.type_diagnostic
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = 'diagnostic';

insert into omop.observation (
    observation_id, person_id, observation_concept_id, observation_date,
    observation_type_concept_id, visit_occurrence_id, observation_source_value,
    observation_source_concept_id
)
select
    diagnostic.row_id * 100 + meaning.rank, diagnostic.patient_id, meaning.concept_id,
    diagnostic.date_recueil, recorded.concept_id, diagnostic.sejour_id, diagnostic.code_cim10,
    meaning.source_concept_id
from core.diagnostic
join shown on shown.person_id = diagnostic.patient_id
join meaning on meaning.kind = 'CIM10' and meaning.value = diagnostic.code_cim10
    and meaning.domain_id = 'Observation'
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = 'diagnostic';

insert into omop.procedure_occurrence (
    procedure_occurrence_id, person_id, procedure_concept_id, procedure_date, procedure_datetime,
    procedure_type_concept_id, visit_occurrence_id, procedure_source_value,
    procedure_source_concept_id
)
select
    acte.row_id * 100 + meaning.rank, acte.patient_id, meaning.concept_id, acte.date_acte::date,
    acte.date_acte, recorded.concept_id, acte.sejour_id, acte.code_ccam, meaning.source_concept_id
from core.acte
join shown on shown.person_id = acte.patient_id
join meaning on meaning.kind = 'CCAM' and meaning.value = acte.code_ccam
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = 'acte';

insert into omop.measurement (
    measurement_id, person_id, measurement_concept_id, measurement_date, measurement_datetime,
    measurement_type_concept_id, operator_concept_id, value_as_number, unit_concept_id, range_low,
    range_high, visit_occurrence_id, measurement_source_value, measurement_source_concept_id,
    unit_source_value, value_source_value
)
select
    result.row_id * 100 + meaning.rank, result.patient_id, meaning.concept_id, result.at::date,
    result.at, recorded.concept_id, operator.concept_id, result.valeur, unit.concept_id,
    result.borne_inf, result.borne_sup, result.sejour_id, result.code_loinc,
    meaning.source_concept_id, result.unite, concat(result.comparateur, result.valeur)
from (
    select 'biologie' as origin, row_id, patient_id, sejour_id, code_loinc, comparateur, valeur,
        unite, borne_inf, borne_sup, date_prelevement as at
    from core.biologie
    union all
    select 'mesure', row_id, patient_id, sejour_id, code_loinc, null, valeur, unite, null, null,
        date_mesure
    from core.mesure
) as result
join shown on shown.person_id = result.patient_id
join meaning on meaning.kind = 'LOINC' and meaning.value = result.code_loinc
join meaning as unit on unit.kind = 'UCUM' and unit.value = result.unite
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = result.origin
left join meaning as operator on operator.kind = 'eds:comparateur'
    and operator.value = result.comparateur;

insert into omop.drug_exposure (
    drug_exposure_id, person_id, drug_concept_id, drug_exposure_start_date,
    drug_exposure_start_datetime, drug_exposure_end_date, drug_exposure_end_datetime,
    verbatim_end_date, drug_type_concept_id, quantity, route_concept_id, provider_id,
    visit_occurrence_id, drug_source_value, drug_source_concept_id, route_source_value,
    dose_unit_source_value
)
select
    drug.row_id * 100 + meaning.rank, drug.patient_id, meaning.concept_id, drug.began,
    drug.began_at, coalesce(drug.ended, drug.began), drug.ended_at, drug.ended,
    recorded.concept_id, drug.quantite, route.concept_id, drug.prescripteur_rpps, drug.sejour_id,
    drug.code_atc, meaning.source_concept_id, drug.voie, drug.unite
from (
    select 'prescription' as origin, row_id, patient_id, sejour_id, code_atc, voie,
        prescripteur_rpps, null::numeric as quantite, null as unite, date_debut as began,
        null::timestamp as began_at, date_fin as ended, null::timestamp as ended_at
    from core.prescription
    union all
    select 'administration', row_id, patient_id, sejour_id, code_atc, voie, null, quantite, unite,
        date_debut::date, date_debut, date_fin::date, date_fin
    from core.administration
) as drug
join shown on shown.person_id = drug.patient_id
join meaning on meaning.kind = 'ATC' and meaning.value = drug.code_atc
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = drug.origin
left join meaning as route on route.kind = 'eds:voie' and route.value = drug.voie;

-- What is known of someone runs from their first event to their last.
insert into omop.observation_period (
    observation_period_id, person_id, observation_period_start_date, observation_period_end_date,
    period_type_concept_id
)
select event.person_id, event.person_id, min(event.began), max(event.ended), recorded.concept_id
from (
    select visit_occurrence.person_id, visit_start_date as began, visit_end_date as ended
    from omop.visit_occurrence join shown using (person_id)
    union all
    select measurement.person_id, measurement_date, measurement_date
    from omop.measurement join shown using (person_id)
    union all
    select condition_occurrence.person_id, condition_start_date, condition_start_date
    from omop.condition_occurrence join shown using (person_id)
    union all
    select procedure_occurrence.person_id, procedure_date, procedure_date
    from omop.procedure_occurrence join shown using (person_id)
    union all
    -- The day it was prescribed: a treatment may be planned for later.
    select prescription.patient_id, date_prescription, date_prescription
    from core.prescription join shown on shown.person_id = prescription.patient_id
    union all
    select administration.patient_id, date_debut::date, coalesce(date_fin, date_debut)::date
    from core.administration join shown on shown.person_id = administration.patient_id
) as event
join meaning as recorded on recorded.kind = 'eds:recorded' and recorded.value = 'periode'
group by event.person_id, recorded.concept_id;
