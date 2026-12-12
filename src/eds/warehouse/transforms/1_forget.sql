-- Takes people, or stays, out of `core` for good.
--
-- Reads `forgotten` (a pseudonym, and whether it was a person's or a stay's).
-- Leaves in `leaving` the people who go, and in `touched` those whose OMOP rows
-- are to be worked out again: them, and whoever one of these stays was said to
-- be of.

create temp table leaving on commit drop as
select person.person_id
from core.person join forgotten using (pseudonym)
where forgotten.was = 'person';

create temp table lost on commit drop as
select stay.stay_id
from core.stay join forgotten using (pseudonym)
where forgotten.was = 'stay'
union
select sejour.sejour_id from core.sejour join leaving on leaving.person_id = sejour.patient_id;

create temp table touched (person_id integer primary key) on commit drop;
insert into touched
select person_id from leaving
union
select sejour.patient_id from core.sejour join lost on lost.stay_id = sejour.sejour_id;
analyze leaving, lost, touched;

delete from core.administration using leaving where patient_id = person_id;
delete from core.administration using lost where sejour_id = stay_id;
delete from core.prescription using leaving where patient_id = person_id;
delete from core.prescription using lost where sejour_id = stay_id;
delete from core.mesure using leaving where patient_id = person_id;
delete from core.mesure using lost where sejour_id = stay_id;
delete from core.biologie using leaving where patient_id = person_id;
delete from core.biologie using lost where sejour_id = stay_id;
delete from core.acte using leaving where patient_id = person_id;
delete from core.acte using lost where sejour_id = stay_id;
delete from core.diagnostic using leaving where patient_id = person_id;
delete from core.diagnostic using lost where sejour_id = stay_id;
delete from core.passage using leaving where patient_id = person_id;
delete from core.passage using lost where sejour_id = stay_id;
delete from core.sejour using leaving where patient_id = person_id;
delete from core.sejour using lost where sejour_id = stay_id;
delete from core.patient using leaving where patient_id = person_id;
