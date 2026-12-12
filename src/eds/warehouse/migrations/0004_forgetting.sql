-- A stay that goes is looked for in every table that names one: without these,
-- each would be read whole, for each stay.
create index passage_stay on core.passage (sejour_id);
create index diagnostic_stay on core.diagnostic (sejour_id);
create index acte_stay on core.acte (sejour_id);
create index biologie_stay on core.biologie (sejour_id);
create index mesure_stay on core.mesure (sejour_id);
create index prescription_stay on core.prescription (sejour_id);
create index administration_stay on core.administration (sejour_id);
