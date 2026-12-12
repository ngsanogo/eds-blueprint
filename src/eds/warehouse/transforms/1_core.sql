-- From a deposit to `core`: what the source says of these patients replaces
-- what it had said of them.
--
-- Reads `incoming_deposit` (one row) and one `incoming_` table for each table
-- of the dictionary, which `loading.py` fills. Leaves in `touched` the people
-- whose OMOP rows are to be worked out again.

-- Numbers are given in the order of the pseudonyms, which are random: in that
-- of the file, they would follow the hospital's own numbers.
insert into core.person (pseudonym)
select patient_id from incoming_patient
where not exists (select from core.person where pseudonym = patient_id)
order by patient_id;

insert into core.stay (pseudonym)
select sejour_id from incoming_sejour
where not exists (select from core.stay where pseudonym = sejour_id)
order by sejour_id;

insert into core.professional (pseudonym)
select distinct prescripteur_rpps from incoming_prescription
where prescripteur_rpps is not null
    and not exists (select from core.professional where pseudonym = prescripteur_rpps)
order by prescripteur_rpps;

create temp table arriving on commit drop as
select person.person_id, person.pseudonym
from core.person join incoming_patient on person.pseudonym = incoming_patient.patient_id;

create temp table staying on commit drop as
select stay.stay_id, stay.pseudonym, arriving.person_id
from incoming_sejour
join core.stay on stay.pseudonym = incoming_sejour.sejour_id
join arriving on arriving.pseudonym = incoming_sejour.patient_id;

analyze arriving, staying;

-- A stay the hospital has since given to another patient takes along whatever
-- any source said of it.
create temp table moved on commit drop as
select distinct held.sejour_id as stay_id, held.patient_id as was, staying.person_id as now
from core.sejour as held
join staying on staying.stay_id = held.sejour_id
where held.patient_id <> staying.person_id;

create temp table touched (person_id integer primary key) on commit drop;
insert into touched select person_id from arriving union select was from moved;
analyze touched, moved;

update core.sejour as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.passage as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.diagnostic as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.acte as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.biologie as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.mesure as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.prescription as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;
update core.administration as held set patient_id = moved.now from moved
where held.patient_id = moved.was and held.sejour_id = moved.stay_id;

create temp table replaced on commit drop as
select deposit_id from core.deposit
where source = (select source from incoming_deposit);

delete from core.patient using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.sejour using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.passage using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.diagnostic using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.acte using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.biologie using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.mesure using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.prescription using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);
delete from core.administration using arriving
where patient_id = person_id and deposit_id in (select deposit_id from replaced);

-- For the same reason, rows follow their person and not the file.
insert into core.patient (
    deposit_id, patient_id, date_naissance, sexe, code_geographique, date_deces, source_deces,
    date_recueil
)
select
    deposit_id, person_id, date_naissance, sexe, code_geographique, date_deces, source_deces,
    date_recueil
from incoming_deposit, incoming_patient
join arriving on arriving.pseudonym = patient_id
order by person_id;

insert into core.sejour (
    deposit_id, patient_id, sejour_id, finess, type_sejour, mode_entree, mode_sortie, date_debut,
    date_fin
)
select
    deposit_id, person_id, stay_id, finess, type_sejour, mode_entree, mode_sortie, date_debut,
    date_fin
from incoming_deposit, incoming_sejour
join staying on staying.pseudonym = sejour_id
order by person_id;

insert into core.passage (
    deposit_id, patient_id, sejour_id, code_unite, date_debut, date_fin
)
select deposit_id, person_id, stay_id, code_unite, date_debut, date_fin
from incoming_deposit, incoming_passage
join staying on staying.pseudonym = sejour_id
order by person_id;

insert into core.diagnostic (
    deposit_id, patient_id, sejour_id, code_cim10, type_diagnostic, date_recueil
)
select deposit_id, person_id, stay_id, code_cim10, type_diagnostic, date_recueil
from incoming_deposit, incoming_diagnostic
join staying on staying.pseudonym = sejour_id
order by person_id;

insert into core.acte (deposit_id, patient_id, sejour_id, code_ccam, date_acte)
select deposit_id, person_id, stay_id, code_ccam, date_acte
from incoming_deposit, incoming_acte
join staying on staying.pseudonym = sejour_id
order by person_id;

insert into core.biologie (
    deposit_id, patient_id, sejour_id, code_loinc, comparateur, valeur, unite, borne_inf,
    borne_sup, date_prelevement
)
select
    deposit_id, arriving.person_id, stay_id, code_loinc, comparateur, valeur, unite, borne_inf,
    borne_sup, date_prelevement
from incoming_deposit, incoming_biologie
join arriving on arriving.pseudonym = patient_id
left join staying on staying.pseudonym = sejour_id
order by arriving.person_id;

insert into core.mesure (
    deposit_id, patient_id, sejour_id, code_loinc, valeur, unite, date_mesure
)
select deposit_id, arriving.person_id, stay_id, code_loinc, valeur, unite, date_mesure
from incoming_deposit, incoming_mesure
join arriving on arriving.pseudonym = patient_id
left join staying on staying.pseudonym = sejour_id
order by arriving.person_id;

insert into core.prescription (
    deposit_id, patient_id, sejour_id, code_atc, code_ucd, voie, prescripteur_rpps,
    date_prescription, date_debut, date_fin
)
select
    deposit_id, arriving.person_id, stay_id, code_atc, code_ucd, voie, professional_id,
    date_prescription, date_debut, date_fin
from incoming_deposit, incoming_prescription
join arriving on arriving.pseudonym = patient_id
left join staying on staying.pseudonym = sejour_id
left join core.professional on professional.pseudonym = prescripteur_rpps
order by arriving.person_id;

insert into core.administration (
    deposit_id, patient_id, sejour_id, code_atc, code_ucd, voie, quantite, unite, date_debut,
    date_fin
)
select
    deposit_id, arriving.person_id, stay_id, code_atc, code_ucd, voie, quantite, unite, date_debut,
    date_fin
from incoming_deposit, incoming_administration
join arriving on arriving.pseudonym = patient_id
left join staying on staying.pseudonym = sejour_id
order by arriving.person_id;
