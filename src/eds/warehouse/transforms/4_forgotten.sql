-- Once `omop` holds no row of theirs: the numbers of those who left.

delete from omop.person using leaving where person.person_id = leaving.person_id;
delete from core.stay using lost where stay.stay_id = lost.stay_id;
delete from core.person using leaving where person.person_id = leaving.person_id;
