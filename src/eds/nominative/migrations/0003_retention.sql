-- The warehouse says who has left it: nothing of theirs is kept here either.
--
-- The account that pseudonymises cannot delete by itself. This does it with
-- its owner's rights, and writes in the server's log how many were asked for
-- and how many went, where that account cannot take it back.
create function correspondence.leave(pseudonyms bytea[])
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
    people integer;
    stays integer;
    professionals integer;
begin
    with gone as (
        delete from correspondence.person where pseudonym = any (leave.pseudonyms)
        returning pseudonym
    )
    insert into correspondence.forgotten (pseudonym, was) select pseudonym, 'person' from gone;
    get diagnostics people = row_count;
    with gone as (
        delete from correspondence.stay where pseudonym = any (leave.pseudonyms)
        returning pseudonym
    )
    insert into correspondence.forgotten (pseudonym, was) select pseudonym, 'stay' from gone;
    get diagnostics stays = row_count;
    delete from correspondence.professional where pseudonym = any (leave.pseudonyms);
    get diagnostics professionals = row_count;
    if people + stays + professionals > 0 then
        raise log 'left the warehouse, told by %: people %, stays %, professionals %',
            session_user, people, stays, professionals;
    end if;
    return people;
end
$$;
revoke all on function correspondence.leave from public;
grant execute on function correspondence.leave to eds_pseudonymisation;
