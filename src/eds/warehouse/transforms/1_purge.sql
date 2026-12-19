-- Takes out of `core` the rows whose retention is over, and those the site has
-- withdrawn.
--
-- Reads `retention` (one row: the first day of collection that is kept, and
-- today) and `withdrawn` (a source, and a table it gave). A row goes on the
-- rule the check of a deposit follows: by its own date, or because the patient
-- or the stay it refers to goes, as the same source gave them. All that a
-- research gave goes once its time is up.
-- Leaves in `purged` the rows that went, and in `forgotten` the people and
-- stays of whom nothing is left.

create temp table kept_from on commit drop as
select
    deposit.deposit_id, deposit.source,
    case when deposit.kept_until < retention.today then 'infinity' else retention.oldest end as day
from core.deposit, retention;

create temp table old_patient on commit drop as
select kept_from.source, patient.patient_id
from core.patient join kept_from using (deposit_id)
where patient.date_recueil < kept_from.day
    or (kept_from.source, 'patient') in (select source, table_id from withdrawn);
analyze old_patient;

create temp table old_stay on commit drop as
select kept_from.source, sejour.sejour_id
from core.sejour join kept_from using (deposit_id)
where sejour.date_debut < kept_from.day
    or (kept_from.source, sejour.patient_id) in (select source, patient_id from old_patient)
    or (kept_from.source, 'sejour') in (select source, table_id from withdrawn);
analyze old_stay;

create temp table purged (source text, table_id text, person_id integer) on commit drop;

with gone as (
    delete from core.administration as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_debut < kept_from.day
        or (kept_from.source, held.patient_id) in (select source, patient_id from old_patient)
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'administration') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'administration', patient_id from gone;

with gone as (
    delete from core.prescription as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_prescription < kept_from.day
        or (kept_from.source, held.patient_id) in (select source, patient_id from old_patient)
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'prescription') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'prescription', patient_id from gone;

with gone as (
    delete from core.mesure as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_mesure < kept_from.day
        or (kept_from.source, held.patient_id) in (select source, patient_id from old_patient)
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'mesure') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'mesure', patient_id from gone;

with gone as (
    delete from core.biologie as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_prelevement < kept_from.day
        or (kept_from.source, held.patient_id) in (select source, patient_id from old_patient)
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'biologie') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'biologie', patient_id from gone;

with gone as (
    delete from core.acte as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_acte < kept_from.day
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'acte') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'acte', patient_id from gone;

with gone as (
    delete from core.diagnostic as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_recueil < kept_from.day
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'diagnostic') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'diagnostic', patient_id from gone;

with gone as (
    delete from core.passage as held using kept_from
    where held.deposit_id = kept_from.deposit_id and (
        held.date_debut < kept_from.day
        or (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
        or (kept_from.source, 'passage') in (select source, table_id from withdrawn)
    )
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'passage', patient_id from gone;

with gone as (
    delete from core.sejour as held using kept_from
    where held.deposit_id = kept_from.deposit_id
        and (kept_from.source, held.sejour_id) in (select source, sejour_id from old_stay)
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'sejour', patient_id from gone;

with gone as (
    delete from core.patient as held using kept_from
    where held.deposit_id = kept_from.deposit_id
        and (kept_from.source, held.patient_id) in (select source, patient_id from old_patient)
    returning kept_from.source, held.patient_id
)
insert into purged select source, 'patient', patient_id from gone;

-- Another source may still speak of them. Until now everyone had a row there, and so
-- `not exists` would let PostgreSQL expect nobody: it would read the list again for each.
create temp table forgotten on commit drop as
select person.pseudonym, 'person' as was
from core.person
join (
    select patient_id from old_patient except select patient_id from core.patient
) as gone on gone.patient_id = person.person_id
union all
select stay.pseudonym, 'stay'
from core.stay
join (
    select sejour_id from old_stay except select sejour_id from core.sejour
) as gone on gone.sejour_id = stay.stay_id;
analyze purged, forgotten;
