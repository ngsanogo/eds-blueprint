-- What runs with its owner's rights looks for what it names in `pg_catalog`
-- first. An empty path put before it the temporary types of whoever calls, and
-- the account that brings identities in may make some.

do $$
declare
    one regprocedure;
begin
    for one in select oid from pg_proc where pronamespace = 'correspondence'::regnamespace loop
        execute format('alter function %s set search_path = pg_catalog, pg_temp', one);
    end loop;
end $$;
