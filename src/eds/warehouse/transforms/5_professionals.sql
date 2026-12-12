-- The professionals no prescription names any more. Leaves them in `unnamed`.

create temp table unnamed on commit drop as
select professional_id, pseudonym from core.professional
where not exists (select from core.prescription where prescripteur_rpps = professional_id);
analyze unnamed;

insert into core.gone (pseudonym, was) select pseudonym, 'professional' from unnamed
on conflict (pseudonym) do update set gone_at = now();
delete from omop.provider using unnamed where provider_id = professional_id;
delete from core.professional using unnamed
where professional.professional_id = unnamed.professional_id;
