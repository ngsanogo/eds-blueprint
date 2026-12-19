-- The airlock: a table that leaves a workspace was asked out by a member of
-- its project, checked here, and accepted by someone else (ADR 37).
--
-- A member asks from their own session: its account says who they are, and for
-- which project they work.
-- Who accepts comes through a service, which says who its user is, as the
-- identity provider told it. The rules are held here all the same.
--
-- What keeps a call from being answered has a code of its own, which
-- `exports.py` reads:
--   EX001 not the account of a member          EX006 the sheet cannot be read
--   EX002 no such export                       EX007 a comment is needed
--   EX003 already decided                      EX008 not accepted
--   EX004 the same person cannot decide it     EX009 asked out by someone else
--   EX005 no longer open                       EX010 too many are waiting
--   EX011 a name, a note or a comment that cannot be kept
--
-- A function looks for what it names in `pg_catalog` first: whoever calls one
-- may make temporary types, which an empty path would have put before it.

create schema airlock;
comment on schema airlock is 'What members ask to take out of their workspace, and who accepted it';
grant usage on schema airlock to eds_airlock;

-- Someone, by the name they sign in with, made of what an account may be made
-- of: nothing that reads like another letter. It goes in the server's log.
create domain airlock.member as text check (value ~ '^[A-Za-z0-9][A-Za-z0-9._@-]{0,39}$');

create table airlock.export (
    number bigint generated always as identity primary key,
    project text not null,
    -- What the file is called once it is out.
    name text not null check (name ~ '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$'),
    requested_by airlock.member not null,
    requested_at timestamptz not null default clock_timestamp(),
    -- SHA-256 of the file as it leaves.
    digest bytea not null check (octet_length(digest) = 32),
    lines integer not null check (lines > 0),
    -- Which columns say how many people each line is about, as their member
    -- said. Their rank: a title is a cell of the file.
    counts integer[] not null,
    -- Why the checks refused it, which put it in quarantine. Empty: they found nothing.
    refused_for text[] not null check (refused_for <@ array[
        'identifier', 'no-count', 'small-count', 'unreadable-count', 'extreme', 'long-text',
        'formula'
    ]),
    decided_by airlock.member,
    decided_at timestamptz,
    accepted boolean,
    comment text check (comment ~ '[A-Za-z0-9]' and char_length(comment) <= 2000),
    -- Undecided, it lapses after a month; accepted, it may be taken for a week.
    open_until timestamptz not null default clock_timestamp() + interval '30 days',
    taken_at timestamptz,
    check (num_nulls(decided_by, decided_at, accepted) in (0, 3)),
    check (lower(decided_by) <> lower(requested_by)),
    check (comment is null or accepted is not null),
    -- What was refused says why, and so does what leaves in spite of the checks.
    check (accepted is null or comment is not null or (accepted and refused_for = '{}')),
    check (taken_at is null or accepted is true)
);
comment on table airlock.export is 'Never deleted: who asked what out, what the checks said, and who accepted it';

create table airlock.file (
    export bigint primary key references airlock.export,
    -- What the member says of it to whoever decides.
    note text not null check (note ~ '[A-Za-z0-9]' and char_length(note) <= 2000),
    sheet text not null
);
comment on table airlock.file is 'The files themselves, for as long as their export is open';

create table airlock.requester (
    member text primary key,
    asked_at timestamptz not null
);
comment on table airlock.requester is 'Who ever asked: the requests of one person wait for one another here';

-- How many people a line is about, at least. Ten is the European rule for what
-- researchers take out; the French health insurance publishes nothing under 11.
create function airlock.fewest()
returns bigint
language sql immutable set search_path = pg_catalog, pg_temp
as $$ select 11::bigint $$;

-- The words of a column's title: without accents, capitals or punctuation.
create function airlock.words(title text)
returns text
language sql immutable set search_path = pg_catalog, pg_temp
as $$
    select btrim(regexp_replace(
        lower(regexp_replace(
            regexp_replace(
                normalize(
                    regexp_replace(title, '\mn *[°º]', 'numero ', 'gi'), nfkd
                ),
                '[\u0300-\u036f]', '', 'g'
            ),
            '([[:lower:][:digit:]])([[:upper:]])', '\1 \2', 'g'
        )),
        '[^a-z0-9]+', ' ', 'g'
    ))
$$;

-- Whether a title announces who someone is, or the number of one person, one
-- stay, one row. Each family of words is written once, the short forms of the
-- hospitals' own files among them (`NUM_SEJ`, `DT_NAISS`).
create function airlock.names_someone(title text)
returns boolean
language sql immutable set search_path = pg_catalog, pg_temp
as $$
    with family as (
        select
            'patiente?|pat|personne|person|malade|usager|assuree?|participante?|beneficiaire|individu|subject|sujet' as someone,
            'sejour|sej|stay|visite?|venue|dossier|encounter|hospitalisation|hospit|admission|passage|inclusion' as stay,
            'id|ids|idt|ident|num|nume|numero|number|no|nr|cle|key|ref|reference|source' as number,
            'noms?|names?|prenoms?|initiales?|initials?' as name,
            'naissance|naiss|nais|birth|deces|dcd|dc|death' as life,
            'date|datetime|dates|dat|dt' as day
    ), said as (
        select airlock.words(title) as words
    )
    select
        -- Nothing else is meant by these.
        words ~ '\m(nir|nia|ins|nss|ssn|ipp|iep|nip|nda|rpps|adeli|matricules?|identifiants?|identifiers?|identite|identity|u?subjid|dob|ddn)\M'
        or words ~ '\m(prenoms?|nomprenoms?|prenomnoms?|initiales?|initials|forenames?|surnames?|firstname|lastname|fullname|pseudonyme?s?)\M'
        or words ~ '\m(e?mails?|courriels?|tel|telephones?|portables?|phones?|fax|adresses?|address)\M(?! par\M)'
        or words ~ '\m((ne|nee|ne e) le|secu|securite sociale)\M'
        or words ~ '^(noms?|names?|pseudo|patient|personne|person|malade|naissance|birth|birthday|birthdate)$'
        -- Glued, in either order: `patientid`, `NUMSEJ`, `DATENAISS`.
        or words ~ ('\m(' || number || '|code|' || name || ')(' || someone || '|' || stay || '|ipp|iep|nip|nda|nir|secu)\M')
        or words ~ ('\m(' || someone || '|' || stay || ')(' || number || '|' || name || ')\M')
        or words ~ ('\m(' || day || ')(' || life || ')\M')
        or words ~ ('\m(' || day || '|jour|day)\M.*\m(' || life || ')\M')
        or words ~ ('\m(' || life || ')\M.*\m(' || day || ')\M')
        -- The plural is left alone where it counts: `patients`, `number of stays`.
        or (
            words !~ '^(nb|nbr|nbre|nombre|number of|count|effectifs?|total|taux|rate|part|pct|pourcentage|proportion|moyenne|mean|mediane?|somme|sum|duree|length|cout|cost)\M'
            and (
                words ~ ('\m(' || number || ')\M.*\m(' || someone || '|' || stay || ')\M')
                or words ~ ('\m(' || someone || '|' || stay || ')\M.*\m(' || number || ')\M')
                or words ~ ('\m(' || name || ')\M.*\m(' || someone || ')s?\M')
                or words ~ ('\m(' || someone || ')s?\M.*\m(' || name || ')\M')
                or words ~ ('\mcode (du |de la |de l |d )?(' || someone || '|' || stay || ')\M')
            )
        )
        or words ~ ('\m(' || name || ')\M.*\m(medecins?|praticiens?|soignants?|doctors?|physicians?|providers?|mere|pere|conjointe?|mother|father|spouse)\M')
        or words ~ ('\m(medecins?|praticiens?|soignants?|doctors?|physicians?|providers?)\M.*\m(' || name || ')\M')
        or words ~ '\mnoms? (complets?|de naissance|naissance|de famille|famille|d usage|usage|usuels?|marital|de jeune fille|jeune fille|d epoux|d epouse|epoux|epouse)$'
        or words ~ '\m(full|given|family|first|last|middle|maiden|birth)\M.*\mnames?\M'
        -- A concept, a domain: a code of the vocabulary.
        or (words ~ '\m(ids?|idt)\M' and words !~ '\m(concept|vocabulary|domain|class|relationship|unit|type)\M')
    from family, said
$$;

-- Whether a value has the shape of an electronic address, a telephone, a
-- national number or a pseudonym, however it is cut. A number with decimals
-- is none of them, and is taken off first: many have as many digits.
create function airlock.points_to_someone(cell text)
returns boolean
language sql immutable set search_path = pg_catalog, pg_temp
as $$
    select folded ~ '[^[:space:]@]@[^[:space:]@]+\.[^[:space:]@]'
        or folded ~ '(?<![[:alnum:]])0[1-9][^[:alnum:],;]{0,3}[0-9]{2}([^[:alnum:],;]{0,3})[0-9]{2}(?:\1[0-9]{2}){2}(?![0-9])'
        or folded ~ '(?:\+|(?<![[:alnum:]])00[^[:alnum:]]{0,3})[1-9](?:[^[:alnum:]]{0,3}[0-9]){8,14}(?![0-9])'
        -- What begins with 34009 and has thirteen digits is the code of a medicine.
        or folded ~* replace(
            '(?<![[:alnum:]])(?!34009[0-9]{8}(?![0-9]))[1-478]_[0-9]{2}_(?:0[1-9]|1[0-2]|[2-9][0-9])_[0-9][0-9ab]_[0-9]{3}_[0-9]{3}(?:_[0-9]{2})?(?![0-9])',
            '_', '[^[:alnum:]]{0,3}'
        )
        -- The same as a spreadsheet shows a large number.
        or folded ~ '(?<![[:alnum:]])[1-478](?:[0-9]{2})?([ .,''])[0-9]{3}(?:\1[0-9]{3}){3}(?![ .,'']?[0-9])'
        or regexp_replace(folded, '[^[:alnum:]~]', '', 'g') ~* '[0-9a-f]{32}'
    from (
        select regexp_replace(
            -- What a program adds to a whole number is not a decimal.
            regexp_replace(normalize(cell, nfkc), '([0-9])[.,]0+(?![0-9])', '\1', 'g'),
            '(?<![0-9.,+])(?:0|[1-9][0-9]{0,7})[.,][0-9]+(?![0-9.,])', '~', 'g'
        )
    ) as of_cell (folded)
$$;

-- Whether words say that something is a minimum, a maximum or a range: the
-- youngest, the longest stay are somebody's. A minute is no minimum, a bound
-- of an interval is nobody's, and the Mini-Mental is an examination.
create function airlock.says_extreme(said text, is_title boolean)
returns boolean
language sql immutable set search_path = pg_catalog, pg_temp
as $$
    with of_it as (
        select airlock.words(regexp_replace(regexp_replace(
            said, '(/|[0-9])\s*min(utes?)?\M', '\1', 'gi'),
            '\m(dur[ée]e|d[ée]lai|temps|attente|time|duration|delay)\M([^][()]*)[[(]\s*min(utes?)?\s*[])]', '\1\2', 'gi'
        )) as words
    )
    select words !~ '\m(ic|ci|ic ?[0-9]+|ci ?[0-9]+|confiance|confidence|bornes?|bounds?)\M'
        and words !~ '\mmini mental\M'
        and case when is_title then
            words ~ '\m(mini?|maxi?|minimum|maximum|minimale?s?|maximale?s?|minimaux|maximaux|extremes?|etendue|range|p0|p1|p99|p100|oldest|youngest|longest|shortest|highest|lowest|plus (agee?s?|jeunes?|long|longue|court|courte|eleve|elevee|bas|basse))\M'
            or words ~ '\m(age|duree|delai|poids|taille|score|valeur|val|sejour|los)(min|max)\M'
        else
            words ~ '^(mini?|maxi?|minimum|maximum|minimale?|maximale?|extremes?|etendue|range|p0|p1|p99|p100)$'
            or words ~ '^(min|max|minimum|maximum)\M|\m(min|max|minimum|maximum|etendue|range)$'
            or (words ~ '\mmin(i|imum)?\M' and words ~ '\mmax(i|imum)?\M')
        end
    from of_it
$$;

-- Whether a spreadsheet would take a text for a formula. A number may have a
-- sign, with its interval or its stars after it, or a unit; and a word may
-- follow a dash.
create function airlock.runs(written text)
returns boolean
language sql immutable set search_path = pg_catalog, pg_temp
as $$
    select written ~ '^[=@＝＠]' or (
        written ~ '^[-+－＋]'
        and written !~* '^[-+]([0-9]*[.,]?[0-9]+(e[-+]?[0-9]+)?|[0-9]{1,3}([ \u00a0\u202f][0-9]{3})+)?( ?%)?( ?[*]{1,4}|( ?± ?| ?[[(])[-+0-9.,;:% \u00a0\u202f±–]*[])]?( ?[*]{1,4})?|[])]( ?[*]{1,4})?| [[:alpha:]]+)?$'
        and written !~ '^-( ([[:alpha:]][[:alpha:]''’-]*|[0-9]+))+$'
    )
$$;

-- The cells of a sheet, its titles on line 1. Whatever leaves is written again
-- from these: what was checked and what is read outside are the same thing.
create function airlock.cells(sheet text)
returns table (line integer, place integer, cell text)
language plpgsql immutable set search_path = pg_catalog, pg_temp
as $$
declare
    -- A byte-order mark, and how the lines end, are the machine's that wrote it.
    read text := rtrim(replace(ltrim(cells.sheet, U&'\FEFF'), E'\r\n', E'\n'), E'\n');
    given text[] := string_to_array(read, E'\n');
    titles text := regexp_replace(given[1], '"(?:[^"]|"")*"', '', 'g');
    sign text := case
        when titles like '%;%' then ';' when titles like E'%\t%' then E'\t' else ',' end;
    one text := sign || '(?:"((?:[^"]|"")*)"|([^"' || sign || ']*))';
    width integer;
    wrong bigint;
begin
    if octet_length(cells.sheet) > 1000000 or coalesce(cardinality(given), 0) < 2 then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'it must be a table of text, with titles and one line at least, of 1 MB at most';
    -- A line end for one program and not for another, a letter that hides in a word, a text that
    -- is read backwards: whoever reads the file would not see what was checked.
    elsif read ~ '[\x01-\x08\x0b-\x1f\x7f-\x9f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e\u2060-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e01ef]' then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'it holds a character that does not show';
    end if;
    select min(number) into wrong
    from unnest(given) with ordinality as written (line, number)
    where sign || written.line !~ ('^(?:' || one || ')+$');
    if wrong is not null then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = format('line %s: a quotation mark is out of place', wrong);
    end if;
    width := regexp_count(sign || given[1], one);
    select min(number) into wrong
    from unnest(given) with ordinality as written (line, number)
    where regexp_count(sign || written.line, one) <> width;
    if wrong is not null then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = format('line %s: it has not as many cells as there are titles', wrong);
    elsif width > 100 then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'it has more than 100 columns';
    elsif exists (
        select from regexp_matches(sign || given[1], one, 'g') as title (parts)
        where char_length(coalesce(title.parts[1], title.parts[2])) > 255
    ) then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'a title has more than 255 characters';
    end if;
    return query
    select number::integer, found.place::integer,
        btrim(coalesce(replace(found.parts[1], '""', '"'), found.parts[2]), U&' \0009\00A0\202F')
    from unnest(given) with ordinality as written (line, number),
        regexp_matches(sign || written.line, one, 'g') with ordinality as found (parts, place);
end
$$;

-- What the checks say of a sheet, and the sheet as it would leave. They do not
-- say that it is anonymous: they find what a rule can find, and someone looks.
create function airlock.screen(sheet text, counts text[])
returns table (refused_for text[], lines integer, clean text, titles text[], places integer[])
language sql immutable set search_path = pg_catalog, pg_temp
as $$
    -- Read alike whatever the language the server was installed in.
    with every_cell as materialized (
        select line, place, cell collate pg_c_utf8 as cell from airlock.cells(sheet)
    ), title as materialized (
        select place, cell as title, airlock.words(cell) as words, cell = any (counts) as counts
        from every_cell where line = 1
    ), held as (
        select line, cell, title.counts,
            case when not title.counts then null
                when cell ~ '^[0-9]{1,12}([.,]0+)?$' then substring(cell from '^[0-9]+')::bigint
                -- As a spreadsheet shows a large number, then as R writes one.
                when cell ~ '^[0-9]{1,3}([ \u00a0\u202f][0-9]{3}){1,3}$'
                    then regexp_replace(cell, '[^0-9]', '', 'g')::bigint
                when cell ~ '^[1-9]e[+](0[0-9]|1[01])$' then cell::numeric::bigint
            end as people
        from every_cell join title using (place)
        where line > 1
    ), found (reason, is_so) as (
        values
            ('identifier', exists (select from title where airlock.names_someone(title))
                -- The shortest is an address: a@b.c. The longest are refused for their length.
                or exists (
                    select from (
                        select distinct cell from every_cell
                        where char_length(cell) between 5 and 255
                    )
                    where airlock.points_to_someone(cell)
                )),
            -- Nothing says that a line is about several people. One of each, with a
            -- count of what happened to nobody, looked like a table of counts.
            ('no-count', not exists (select from title where counts)
                or 0 = all (select people from held where counts)),
            ('small-count', exists (
                select from held where people between 1 and airlock.fewest() - 1
            )),
            -- One left out may be worked out from the others.
            ('unreadable-count', exists (select from held where counts and people is null)),
            ('extreme', exists (select from title where airlock.says_extreme(title, true))
                or exists (
                    select from (
                        select distinct cell from held
                        where char_length(cell) <= 255
                            and cell ~* '(min|max|extr|p0|p1|p99|range|tendue)'
                    )
                    where airlock.says_extreme(cell, false)
                )),
            -- A concept's name has 255 characters at most.
            ('long-text', exists (select from every_cell where char_length(cell) > 255)),
            -- A spreadsheet would run it.
            ('formula', exists (
                select from every_cell
                where airlock.runs(cell)
                    -- Or cut where a spreadsheet that expects another separator would cut it.
                    or (
                        cell ~ '[,;\t][[:space:]]*[-+=@＝＠－＋]'
                        and exists (
                            select from regexp_split_to_table(cell, '[,;\t]') as cut (part)
                            where airlock.runs(btrim(part))
                        )
                    )
            ))
    )
    select
        array(select reason from found where is_so),
        (select max(line) - 1 from every_cell),
        (
            select string_agg(line_out, E'\n' order by line) || E'\n'
            from (
                select line, string_agg(
                    case when cell ~ E'[",;\t]' then '"' || replace(cell, '"', '""') || '"' else cell end,
                    ';' order by place
                ) as line_out
                from every_cell group by line
            ) as written
        ),
        array(select title from title order by place),
        array(select place from title where counts order by place)
$$;

-- A member asks for a table to leave. Their name and their project are their
-- session's: none is taken.
create function airlock.submit(name text, note text, sheet text, counts text[])
returns table (number bigint, refused_for text[])
language plpgsql security definer set search_path = pg_catalog, pg_temp
    -- What is below reads the same whatever the session was told.
    set standard_conforming_strings = on
as $$
#variable_conflict use_column
declare
    project text := substring(session_user from '^eds_m_([^/]+)/');
    asking text := substring(session_user from '^eds_m_[^/]+/(.+)$');
    counted text[] := coalesce(submit.counts, '{}');
    checked record;
    given bigint;
begin
    if asking is null
        or not pg_has_role(session_user, study.reader(project), 'usage')
    then
        raise exception 'not a member of a project' using errcode = 'EX001';
    end if;
    if submit.name !~ '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$' is not false then
        raise exception 'the name cannot be kept' using errcode = 'EX011',
            detail = 'the file''s name: 80 characters at most, letters without accents, digits, spaces, ".", "_" and "-", the first a letter or a digit';
    elsif airlock.points_to_someone(submit.name) then
        raise exception 'the name cannot be kept' using errcode = 'EX011',
            detail = 'the file''s name: it looks like what points to someone, and the register keeps it';
    elsif (submit.note ~ '[A-Za-z0-9]' and char_length(submit.note) <= 2000) is not true then
        raise exception 'the note cannot be kept' using errcode = 'EX011',
            detail = 'the note: a word at least, and 2000 characters at most';
    end if;
    -- Each is kept until someone decides, and someone has to look at it. Their
    -- other sessions wait here, and none counts what another is about to add.
    insert into airlock.requester values (lower(asking), clock_timestamp())
    on conflict (member) do update set asked_at = excluded.asked_at;
    if (select count(*) from airlock.export
        where lower(requested_by) = lower(asking) and accepted is null
            and open_until > clock_timestamp()) >= 20
    then
        raise exception 'too many are waiting' using errcode = 'EX010';
    elsif cardinality(counted) > 100 then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'it has more than 100 columns';
    end if;
    select * into checked from airlock.screen(submit.sheet, counted);
    if cardinality(checked.titles) > (
        select count(distinct title) from unnest(checked.titles) as one (title) where title <> ''
    ) then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'a column has no title, or the title of another: R and pandas write one without any, for the number of each line, unless told not to';
    elsif not counted <@ checked.titles then
        raise exception 'the sheet cannot be read' using errcode = 'EX006',
            detail = 'no column has the title given for one that counts people';
    end if;
    insert into airlock.export (project, name, requested_by, digest, lines, counts, refused_for)
    values (
        project, submit.name, asking, sha256(convert_to(checked.clean, 'UTF8')),
        checked.lines, checked.places, checked.refused_for
    )
    returning export.number into given;
    insert into airlock.file (export, note, sheet) values (given, submit.note, checked.clean);
    -- Not the name they gave the file, nor what they say of it: the journal is for everyone.
    raise log 'export asked for by %: number %, project %, lines %, checks %',
        asking, given, project, checked.lines,
        case when checked.refused_for = '{}' then 'passed'
            else 'refused, quarantined: ' || array_to_string(checked.refused_for, ' ') end;
    return query select given, checked.refused_for;
end
$$;

-- What someone who may decide reads first. Whoever asked has it in their
-- workspace, and reads it nowhere else before someone accepted it.
create function airlock.read(member airlock.member, export bigint)
returns table (note text, sheet text)
language plpgsql security definer set search_path = pg_catalog, pg_temp
as $$
#variable_conflict use_column
declare
    asked airlock.export;
begin
    select * into asked from airlock.export where number = read.export;
    if not found then
        raise exception 'no such export' using errcode = 'EX002';
    elsif (lower(asked.requested_by) <> lower(read.member)) is not true then
        raise exception 'the same person cannot decide it' using errcode = 'EX004';
    elsif asked.decided_at is not null then
        raise exception 'already decided' using errcode = 'EX003';
    elsif asked.open_until <= clock_timestamp() then
        raise exception 'no longer open' using errcode = 'EX005';
    end if;
    raise log 'export % read by %', read.export, read.member;
    return query select file.note, file.sheet from airlock.file where file.export = read.export;
end
$$;

-- What the checks refused leaves all the same once someone else has looked at
-- it and says why; so says whoever refuses.
create function airlock.decide(
    member airlock.member, export bigint, accepted boolean, comment text default null
)
returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp
as $$
#variable_conflict use_column
declare
    asked airlock.export;
    -- What does not show says nothing.
    said text := case when decide.comment ~ '[A-Za-z0-9]' then btrim(decide.comment, E' \t\r\n') end;
begin
    select * into asked from airlock.export where number = decide.export for update;
    if not found then
        raise exception 'no such export' using errcode = 'EX002';
    elsif asked.decided_at is not null then
        raise exception 'already decided' using errcode = 'EX003';
    elsif asked.open_until <= clock_timestamp() then
        raise exception 'no longer open' using errcode = 'EX005';
    elsif (lower(asked.requested_by) <> lower(decide.member)) is not true then
        raise exception 'the same person cannot decide it' using errcode = 'EX004';
    elsif decide.accepted is null or char_length(said) > 2000 then
        raise exception 'the decision cannot be kept' using errcode = 'EX011',
            detail = 'the decision: accepted or refused, with a comment of 2000 characters at most';
    elsif said is null and not (decide.accepted and asked.refused_for = '{}') then
        raise exception 'a comment is needed' using errcode = 'EX007';
    end if;
    update airlock.export
    set decided_by = decide.member, decided_at = clock_timestamp(), accepted = decide.accepted,
        comment = said, open_until = clock_timestamp() + case when decide.accepted then interval '7 days' else interval '0' end
    where number = decide.export;
    raise log 'export % % by %, checks %', decide.export,
        case when decide.accepted then 'accepted' else 'refused' end, decide.member,
        case when asked.refused_for = '{}' then 'passed' else 'refused' end;
end
$$;

-- The only way out: whoever asked takes what someone else accepted.
create function airlock.take(member airlock.member, export bigint)
returns text
language plpgsql security definer set search_path = pg_catalog, pg_temp
as $$
#variable_conflict use_column
declare
    asked airlock.export;
    held text;
begin
    select * into asked from airlock.export where number = take.export;
    if not found then
        raise exception 'no such export' using errcode = 'EX002';
    elsif (lower(asked.requested_by) = lower(take.member)) is not true then
        raise exception 'asked out by someone else' using errcode = 'EX009';
    elsif asked.accepted is not true then
        raise exception 'not accepted' using errcode = 'EX008';
    elsif asked.open_until <= clock_timestamp() then
        raise exception 'no longer open' using errcode = 'EX005';
    end if;
    select sheet into strict held from airlock.file where export = take.export;
    update airlock.export set taken_at = coalesce(taken_at, clock_timestamp()) where number = take.export;
    raise log 'export % of project % taken by %', take.export, asked.project, take.member;
    return held;
end
$$;

-- A file is of no use here once its export is closed, and is not kept. Run every night.
create function airlock.close_exports()
returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp
as $$
#variable_conflict use_column
declare
    closed integer;
begin
    delete from airlock.file using airlock.export
    where export.number = file.export and export.open_until <= clock_timestamp();
    get diagnostics closed = row_count;
    return closed;
end
$$;

-- A project's accounts may ask, and whoever has none may not.
create or replace function study.open(project text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
    reader text := study.reader(project);
begin
    if not exists (select from pg_roles where rolname = reader) then
        execute format('create role %I nologin', reader);
    end if;
    -- Asked again every minute: what is granted already is left alone.
    if not has_schema_privilege(reader, 'airlock', 'usage') then
        execute format('grant usage on schema airlock to %I', reader);
        execute format('grant execute on function airlock.submit to %I', reader);
    end if;
end $$;

create or replace function study.close(project text) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
    reader text := study.reader(project);
begin
    if exists (select from pg_roles where rolname = reader) then
        execute format('revoke execute on function airlock.submit from %I', reader);
        execute format('revoke usage on schema airlock from %I', reader);
        execute format('drop role %I', reader);
    end if;
end $$;

revoke all on all functions in schema airlock from public;
grant select on airlock.export to eds_airlock;
grant execute on function airlock.read, airlock.decide, airlock.take, airlock.close_exports
    to eds_airlock;
