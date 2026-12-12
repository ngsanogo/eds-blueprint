-- The vocabulary the OMOP tables were worked out with: one row, or none while
-- the site has loaded none. Its owner alone writes it, with the vocabulary.
create table core.vocabulary (
    alone boolean primary key default true check (alone),
    version text not null,
    -- The SHA-256 of the two files it was loaded from; the site may map nothing itself.
    archive bytea not null check (octet_length(archive) = 32),
    map bytea check (octet_length(map) = 32),
    loaded_at timestamptz not null default now()
);
