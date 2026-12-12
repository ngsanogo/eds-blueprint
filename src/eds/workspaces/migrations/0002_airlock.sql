-- An export waits here until someone other than its requester accepts it
-- (ADR 37). The file is kept; the checks' report holds no cell of it.

create schema airlock;
comment on schema airlock is 'Exports waiting to leave, and those that have left';
revoke all on schema airlock from public;
grant usage on schema airlock to eds_airlock;

create table airlock.candidate (
    candidate_id bigint generated always as identity primary key,
    project text not null,
    requester text not null check (char_length(requester) between 1 and 80),
    payload text not null check (octet_length(payload) <= 1000000),
    digest text not null check (digest ~ '^[0-9a-f]{64}$'),
    outcome text not null check (outcome in ('pass', 'fail')),
    report text not null check (char_length(report) between 1 and 2000),
    released boolean not null default false,
    approver text,
    reviewer text,
    check (approver is null or approver <> requester),
    check (reviewer is null or reviewer <> requester),
    check (not released or approver is not null),
    check (not released or outcome = 'pass' or reviewer is not null)
);
comment on table airlock.candidate is 'One file asked out, its checks, and who let it go';

create table airlock.alert (
    candidate_id bigint primary key references airlock.candidate,
    raised_at timestamptz not null default now()
);
comment on table airlock.alert is 'A file the checks refused, raised when it was submitted';

create function airlock.guard() returns trigger
language plpgsql as $$
begin
    if tg_op = 'UPDATE' and new.payload is distinct from old.payload then
        raise exception 'EX005' using errcode = '42501';
    end if;
    if new.released and (new.approver is null or new.approver = new.requester) then
        raise exception 'EX002' using errcode = '42501';
    end if;
    if new.released and new.outcome = 'fail'
        and (new.reviewer is null or new.reviewer = new.requester) then
        raise exception 'EX003' using errcode = '42501';
    end if;
    return new;
end $$;

create trigger guard
    before insert or update on airlock.candidate
    for each row execute function airlock.guard();

-- The person is the role of the session. A name passed beside it would be
-- whoever the caller typed.

-- The database screens the file. A caller cannot hand in a verdict.
create function airlock.classify(
    payload text,
    quasi text[],
    threshold integer,
    k integer
) returns table (reasons text[], nrows integer, classes boolean)
language plpgsql immutable as $$
declare
    first text;
    sep text;
    line text;
    header text[];
    parts text[];
    cell text;
    reasons text[] := '{}';
    nrows integer := 0;
    classes boolean := false;
    count_at integer[] := '{}';
    keys text[] := '{}';
    weights integer[] := '{}';
    key text;
    weight integer;
    place integer;
    identifiers text[] := array[
        'nir', 'nom', 'prenom', 'nom_naissance', 'email', 'mail', 'telephone',
        'address', 'adresse', 'patient', 'name', 'given_name', 'family_name',
        'date_naissance', 'birth_date'
    ];
    row_keys text[] := array[
        'person_id', 'patient_id', 'ipp', 'iep', 'stay_id',
        'visit_occurrence_id', 'pseudonym', 'pseudo'
    ];
    counts text[] := array['effectif', 'effectifs', 'n', 'count', 'counts'];
begin
    if payload is null or payload = '' then
        return query select reasons, 0, false;
        return;
    end if;
    if octet_length(payload) > 1000000 then
        return query select array['SIZE']::text[], 0, false;
        return;
    end if;
    first := split_part(replace(payload, E'\r', ''), E'\n', 1);
    if length(first) - length(replace(first, ';', ''))
        > length(first) - length(replace(first, ',', '')) then
        sep := ';';
    else
        sep := ',';
    end if;
    header := string_to_array(lower(first), sep);
    for place in 1 .. coalesce(array_length(header, 1), 0) loop
        header[place] := btrim(header[place]);
        if header[place] = any (counts) then
            count_at := count_at || place;
        end if;
    end loop;
    if header && identifiers or exists (
        select 1 from unnest(string_to_array(replace(payload, E'\r', ''), E'\n')) as raw_line,
        unnest(string_to_array(raw_line, sep)) as seen
        where btrim(seen) ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'
           or btrim(seen) ~ '^[0-9]{15}$'
    ) then
        reasons := reasons || array['ID'];
    end if;
    if header && row_keys then
        reasons := reasons || array['ROW'];
    end if;
    for line in select raw_line from unnest(string_to_array(rtrim(replace(payload, E'\r', ''), E'\n'), E'\n'))
        with ordinality as lines(raw_line, n) where n > 1 and raw_line <> ''
    loop
        nrows := nrows + 1;
        parts := string_to_array(line, sep);
        if coalesce(array_length(count_at, 1), 0) > 0 then
            foreach place in array count_at loop
                cell := btrim(coalesce(parts[place], ''));
                if cell ~ '^[0-9]+$' and cell::integer > 0 and cell::integer < threshold then
                    if not reasons @> array['SMALL'] then
                        reasons := reasons || array['SMALL'];
                    end if;
                end if;
            end loop;
        end if;
        if quasi is not null and cardinality(quasi) > 0 then
            classes := true;
            key := '';
            foreach cell in array quasi loop
                place := array_position(header, lower(btrim(cell)));
                if place is null then
                    if not reasons @> array['CLASS'] then
                        reasons := reasons || array['CLASS'];
                    end if;
                    key := null;
                    exit;
                end if;
                key := key || '|' || btrim(coalesce(parts[place], ''));
            end loop;
            if key is not null then
                weight := 0;
                if coalesce(array_length(count_at, 1), 0) = 0 then
                    weight := 1;
                else
                    foreach place in array count_at loop
                        cell := btrim(coalesce(parts[place], ''));
                        if cell ~ '^[0-9]+$' then
                            weight := weight + cell::integer;
                        end if;
                    end loop;
                end if;
                place := array_position(keys, key);
                if place is null then
                    keys := keys || key;
                    weights := weights || weight;
                else
                    weights[place] := weights[place] + weight;
                end if;
            end if;
        end if;
    end loop;
    if classes then
        foreach weight in array weights loop
            if weight > 0 and weight < k and not reasons @> array['CLASS'] then
                reasons := reasons || array['CLASS'];
            end if;
        end loop;
    end if;
    return query select reasons, nrows, classes;
end $$;

create function airlock.submit(
    project text,
    payload text,
    quasi text[],
    threshold integer,
    k integer
) returns table (
    out_id bigint,
    out_requester text,
    out_outcome text,
    out_released boolean,
    out_report text
)
language plpgsql security definer set search_path = pg_catalog, airlock, study, public as $$
declare
    id bigint;
    who text;
    found text[];
    nrows integer;
    classes boolean;
    verdict text;
    written text;
    digest text;
begin
    select member into who from study.member
    where slug = project
      and replace(member, '-', '_') = substring(session_user from 7)
      and session_user = 'eds_m_' || replace(member, '-', '_')
      and until >= current_date;
    if who is null then
        raise exception 'EX001' using errcode = '42501';
    end if;
    if threshold < 2 or k < 2 or octet_length(payload) > 1000000 then
        raise exception 'SIZE' using errcode = '22023';
    end if;
    select screened.reasons, screened.nrows, screened.classes
    into found, nrows, classes
    from airlock.classify(payload, quasi, threshold, k) as screened;
    verdict := case when found is null or cardinality(found) = 0 then 'pass' else 'fail' end;
    written := format(
        E'lignes: %s\nrésultat: %s\nrefus: %s\nclasses: %s\nCes contrôles ne suffisent pas à établir que le fichier est anonyme.\n',
        nrows,
        verdict,
        case when found is null or cardinality(found) = 0 then 'aucun' else array_to_string(found, ', ') end,
        case when classes then 'oui' else 'non' end
    );
    digest := encode(sha256(convert_to(payload, 'UTF8')), 'hex');
    insert into airlock.candidate (project, requester, payload, digest, outcome, report)
    values (project, who, payload, digest, verdict, written)
    returning airlock.candidate.candidate_id into id;
    if verdict = 'fail' then
        insert into airlock.alert (candidate_id) values (id);
    end if;
    return query
    select held.candidate_id, held.requester, held.outcome, held.released, held.report
    from airlock.candidate as held where held.candidate_id = id;
end $$;

create function airlock.approve(wanted bigint) returns table (
    out_id bigint,
    out_requester text,
    out_outcome text,
    out_released boolean,
    out_report text
)
language plpgsql security definer set search_path = pg_catalog, airlock as $$
declare
    held airlock.candidate;
    who text;
begin
    who := substring(session_user from 7);
    if session_user <> 'eds_a_' || who then
        raise exception 'EX002' using errcode = '42501';
    end if;
    select * into held from airlock.candidate where airlock.candidate.candidate_id = wanted;
    if not found then
        raise exception 'EX004' using errcode = 'P0002';
    end if;
    if who = held.requester then
        raise exception 'EX002' using errcode = '42501';
    end if;
    if held.outcome <> 'pass' then
        raise exception 'EX003' using errcode = '42501';
    end if;
    update airlock.candidate
    set approver = who, released = true
    where airlock.candidate.candidate_id = wanted;
    return query
    select row.candidate_id, row.requester, row.outcome, row.released, row.report
    from airlock.candidate as row where row.candidate_id = wanted;
end $$;

create function airlock.review(wanted bigint) returns table (
    out_id bigint,
    out_requester text,
    out_outcome text,
    out_released boolean,
    out_report text
)
language plpgsql security definer set search_path = pg_catalog, airlock as $$
declare
    held airlock.candidate;
    who text;
begin
    who := substring(session_user from 7);
    if session_user <> 'eds_a_' || who then
        raise exception 'EX002' using errcode = '42501';
    end if;
    select * into held from airlock.candidate where airlock.candidate.candidate_id = wanted;
    if not found then
        raise exception 'EX004' using errcode = 'P0002';
    end if;
    if who = held.requester then
        raise exception 'EX002' using errcode = '42501';
    end if;
    if held.outcome <> 'fail' then
        raise exception 'EX003' using errcode = '42501';
    end if;
    update airlock.candidate
    set reviewer = who, approver = who, released = true
    where airlock.candidate.candidate_id = wanted;
    return query
    select row.candidate_id, row.requester, row.outcome, row.released, row.report
    from airlock.candidate as row where row.candidate_id = wanted;
end $$;

-- Names who may accept or review. The role is the session; the name is not
-- taken from the caller again.
create function airlock.entitle(who text) returns void
language plpgsql security definer set search_path = pg_catalog, airlock as $$
declare
    role_name text;
begin
    if who !~ '^[a-z][a-z0-9-]{0,40}$' then
        raise exception 'EX002' using errcode = '22023';
    end if;
    role_name := 'eds_a_' || replace(who, '-', '_');
    if not exists (select 1 from pg_roles where rolname = role_name) then
        execute format('create role %I nologin', role_name);
    end if;
    execute format('grant usage on schema airlock to %I', role_name);
    execute format('grant execute on function airlock.approve(bigint) to %I', role_name);
    execute format('grant execute on function airlock.review(bigint) to %I', role_name);
end $$;

create or replace function study.admit(wanted text, who text, until date) returns void
language plpgsql security definer set search_path = pg_catalog, study as $$
declare
    schema_name text;
    role_name text;
begin
    if wanted !~ '^[a-z][a-z0-9-]{0,40}$' or who !~ '^[a-z][a-z0-9-]{0,40}$' then
        raise exception 'PJ004' using errcode = '22023';
    end if;
    schema_name := 's_' || replace(wanted, '-', '_');
    role_name := 'eds_m_' || replace(who, '-', '_');
    if not exists (select 1 from pg_namespace where nspname = schema_name) then
        raise exception 'PJ003' using errcode = 'P0002';
    end if;
    if not exists (select 1 from pg_roles where rolname = role_name) then
        execute format('create role %I nologin', role_name);
    end if;
    execute format('grant usage on schema %I to %I', schema_name, role_name);
    execute format('grant usage on schema airlock to %I', role_name);
    execute format(
        'grant execute on function airlock.submit(text, text, text[], integer, integer) to %I',
        role_name
    );
    insert into study.member (slug, member, until) values (wanted, who, until)
    on conflict (slug, member) do update set until = excluded.until;
end $$;

create function study.close_membership(wanted text, who text) returns void
language plpgsql security definer set search_path = pg_catalog, study as $$
begin
    update study.member set until = current_date - 1
    where slug = wanted and member = who and until >= current_date;
end $$;

revoke all on function airlock.classify(text, text[], integer, integer) from public;
revoke all on function airlock.submit(text, text, text[], integer, integer) from public;
revoke all on function airlock.approve(bigint) from public;
revoke all on function airlock.review(bigint) from public;
revoke all on function airlock.entitle(text) from public;
revoke all on function study.close_membership(text, text) from public;
grant execute on function study.close_membership(text, text) to eds_extraction;
