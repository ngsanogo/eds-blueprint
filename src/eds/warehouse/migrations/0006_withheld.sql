-- Whoever had the use of their data restricted. What was deposited about them
-- stays in `core`, deposits go on replacing it, and `omop`, which is all that
-- studies read, has no row of theirs until they say otherwise.
--
-- The nominative zone says who, each time: someone may be here before any
-- deposit speaks of them, and a warehouse brought back from a backup is told
-- again.
create table core.withheld (
    pseudonym bytea primary key check (octet_length(pseudonym) = 16),
    withheld_at timestamptz not null default now()
);
grant select, insert, delete on core.withheld to eds_loading;

-- How many requests had someone forgotten, withheld or shown again, the most
-- the nominative zone ever said: it says fewer once it was brought back from a
-- backup, and what people asked since is to be recorded again.
create table core.exercised (
    alone boolean primary key default true check (alone),
    requests bigint not null
);
insert into core.exercised (requests) values (0);
grant select, update on core.exercised to eds_loading;
