-- Once `omop` holds no row of theirs: the numbers of those who left, which
-- are remembered as gone.

insert into core.gone (pseudonym, was)
select person.pseudonym, 'person' from core.person join leaving using (person_id)
union all
select stay.pseudonym, 'stay' from core.stay join lost using (stay_id)
on conflict (pseudonym) do update set gone_at = now();

delete from omop.person using leaving where person.person_id = leaving.person_id;
delete from core.stay using lost where stay.stay_id = lost.stay_id;
delete from core.person using leaving where person.person_id = leaving.person_id;
