-- The hospital's data-protection officer is told of each medical emergency
-- that opens identities. What is to be said is written down by the second
-- person's decision, before anyone can read an identity: no call that opens
-- one can undo it.

alter table correspondence.request
    add column officer_told_at timestamptz,
    add check (
        officer_told_at is null
        -- `is true`: an unknown passes a check, and nobody decided yet is one.
        or (purpose = 'medical-emergency' and accepted is true and officer_told_at >= decided_at)
    );
comment on column correspondence.request.officer_told_at is 'When the hospital''s mail relay took the message';

-- Whoever reads the register, the traces or the officer's mail reads the
-- reference. Asked of new requests alone, hence not a check of the table:
-- one recorded before this is still decided on, and told.
create function correspondence.names_nobody()
returns trigger
language plpgsql set search_path = ''
as $$
begin
    if new.reference ~* '[0-9a-f]{32}' then
        raise exception 'a reference holds no pseudonym' using errcode = 'check_violation';
    end if;
    return new;
end
$$;
create trigger request_reference_names_nobody
before insert on correspondence.request
for each row execute function correspondence.names_nobody();

-- What the officer was not told yet, for as long as it takes: a request that
-- closed meanwhile is told all the same. It names nobody, not even under a
-- reference recorded when it could hold a pseudonym.
create function correspondence.to_tell()
returns table (
    request bigint, reference text, people integer, recorded_by text, recorded_at timestamptz,
    decided_by text, decided_at timestamptz, open_until timestamptz
)
language sql stable security definer set search_path = ''
as $$
    select number, regexp_replace(reference, '[0-9a-f]{32}', '[...]', 'gi'), people, recorded_by, recorded_at, decided_by, decided_at, open_until
    from correspondence.request
    where purpose = 'medical-emergency' and accepted and officer_told_at is null
    order by number
$$;

create function correspondence.told(request bigint)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
    -- The clock of this server may have been put back since: that is no reason
    -- to refuse, and have the same message sent again.
    update correspondence.request set officer_told_at = greatest(now(), decided_at)
    where number = told.request and purpose = 'medical-emergency' and accepted
        and officer_told_at is null;
end
$$;

revoke all on function
    correspondence.names_nobody, correspondence.to_tell, correspondence.told
from public;
grant execute on function correspondence.to_tell, correspondence.told to eds_pseudonymisation;
