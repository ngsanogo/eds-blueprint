-- The keys of this table can be renewed: every row is then read with the keys
-- it was sealed with, and sealed again with the new ones.
--
-- That takes reading every identity, which the account that pseudonymises
-- must never do by itself. Another holds that right, whom nobody signs in as:
-- the server's administrator lends it for a renewal, and takes it back.

create table correspondence.renewal (
    number bigint generated always as identity primary key,
    renewed_at timestamptz not null default now(),
    renewed_by text not null default session_user,
    people bigint not null,
    stays bigint not null,
    professionals bigint not null,
    -- What people said of being in the warehouse.
    words bigint not null
);
comment on table correspondence.renewal is 'Never changed: each time the keys were renewed, and how many rows were sealed again';

grant usage on schema correspondence to eds_renewal;
grant select, update on correspondence.sealed_with to eds_renewal;
grant select, update (mark, identifier, identity, identity_mark) on correspondence.person
    to eds_renewal;
grant select, update (mark, identifier) on correspondence.stay to eds_renewal;
grant select, update (mark, identifier) on correspondence.professional to eds_renewal;
grant select, update (mark, identifier) on correspondence.opposition to eds_renewal;
grant select, insert on correspondence.renewal to eds_renewal;
