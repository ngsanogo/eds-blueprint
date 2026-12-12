-- How long what a source deposited is kept, and what has left the warehouse.

-- The last day the data of a research may be kept, as the catalogue of sources
-- says it. Held here too: a source taken off the catalogue leaves its data,
-- and the day it must go.
alter table core.deposit add kept_until date;

-- The pseudonyms that were here and are not any more. The nominative zone is
-- told them: brought back from a backup, its table would hold them again.
create table core.gone (
    pseudonym bytea primary key check (octet_length(pseudonym) = 16),
    was text not null check (was in ('person', 'stay', 'professional')),
    gone_at timestamptz not null default now()
);

-- What each night's run destroyed, and on whose decision when it was the site's.
create table core.purge (
    purge_id integer generated always as identity primary key,
    purged_at timestamptz not null default now(),
    -- The first day of collection the warehouse still keeps.
    kept_from date not null,
    -- By table, how many rows went.
    removed jsonb not null,
    -- What the site had withdrawn: the source, the decision, its day, and the rows by table.
    withdrawn jsonb not null,
    people integer not null,
    stays integer not null,
    professionals integer not null
);
comment on table core.purge is 'Never changed: what was destroyed, when, and why';

-- A prescriber who goes is looked for in the prescriptions.
create index prescription_professional on core.prescription (prescripteur_rpps);

grant select, insert, update on core.gone to eds_loading;
grant select, insert on core.purge to eds_loading;
