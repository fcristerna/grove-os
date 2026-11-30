BEGIN;

CREATE ROLE faro_application_definer NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS
    NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE faro_application_writer NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS
    NOCREATEDB NOCREATEROLE NOREPLICATION;

ALTER TABLE faro.applications
    ADD COLUMN version bigint NOT NULL DEFAULT 1 CHECK (version > 0);

CREATE SCHEMA faro_application_write;
REVOKE ALL ON SCHEMA faro_application_write FROM PUBLIC, anon, authenticated, service_role;

CREATE TABLE faro_application_write.receipts (
    request_id uuid PRIMARY KEY,
    command jsonb NOT NULL,
    receipt jsonb NOT NULL
);
REVOKE ALL ON faro_application_write.receipts FROM PUBLIC, anon, authenticated, service_role;

GRANT USAGE ON SCHEMA faro TO faro_application_definer;
GRANT SELECT (id, status, version), INSERT (opportunity_id, applied_at),
    UPDATE (status, version) ON faro.applications TO faro_application_definer;
CREATE POLICY application_definer_select ON faro.applications
    FOR SELECT TO faro_application_definer USING (true);
CREATE POLICY application_definer_insert ON faro.applications
    FOR INSERT TO faro_application_definer WITH CHECK (true);
CREATE POLICY application_definer_update ON faro.applications
    FOR UPDATE TO faro_application_definer USING (true) WITH CHECK (true);

GRANT USAGE, CREATE ON SCHEMA faro_application_write TO faro_application_definer;
GRANT SELECT, INSERT ON faro_application_write.receipts TO faro_application_definer;

CREATE FUNCTION faro_application_write.canonical_status(p_status text)
RETURNS text
LANGUAGE plpgsql IMMUTABLE
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    normalized text;
BEGIN
    normalized := CASE lower(btrim(p_status))
        WHEN 'applied' THEN 'sent'
        WHEN 'acknowledged' THEN 'ack'
        WHEN 'online assessment' THEN 'oa'
        WHEN 'interviewing' THEN 'interview'
        ELSE lower(btrim(p_status))
    END;
    IF normalized IS NULL OR normalized NOT IN
        ('sent', 'ack', 'oa', 'interview', 'offer', 'rejected', 'ghosted', 'withdrawn') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Unsupported Faro application status';
    END IF;
    RETURN normalized;
END
$$;

CREATE FUNCTION faro_application_write.replay(p_request_id uuid, p_command jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    previous_command jsonb;
    previous_receipt jsonb;
BEGIN
    IF p_request_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Application request ID is required';
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION USING ERRCODE = '25000', MESSAGE = 'Application writer requires READ COMMITTED';
    END IF;

    -- Serialize a request across both entry points until its transaction ends.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_request_id::text, 164337125));
    SELECT command, receipt INTO previous_command, previous_receipt
        FROM faro_application_write.receipts WHERE request_id = p_request_id;
    IF FOUND AND previous_command <> p_command THEN
        RAISE EXCEPTION USING ERRCODE = 'FW002', MESSAGE = 'Application request ID already used for another command';
    END IF;
    RETURN previous_receipt;
END
$$;

CREATE FUNCTION faro_application_write.record_application(
    p_request_id uuid, p_opportunity_id uuid, p_applied_at date
)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    command jsonb;
    receipt jsonb;
    new_id uuid;
    new_status text;
    new_version bigint;
BEGIN
    IF p_opportunity_id IS NULL OR (p_applied_at IS NOT NULL AND NOT isfinite(p_applied_at)) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'An opportunity and a finite or null date are required';
    END IF;
    command := jsonb_build_object('operation', 'record', 'opportunity_id', p_opportunity_id, 'applied_at', p_applied_at);
    receipt := faro_application_write.replay(p_request_id, command);
    IF receipt IS NOT NULL THEN
        RETURN receipt;
    END IF;

    INSERT INTO faro.applications (opportunity_id, applied_at)
        VALUES (p_opportunity_id, p_applied_at)
        RETURNING id, status, version INTO new_id, new_status, new_version;
    receipt := jsonb_build_object('request_id', p_request_id, 'operation', 'record',
        'application_id', new_id, 'opportunity_id', p_opportunity_id, 'applied_at', p_applied_at,
        'status', new_status, 'version', new_version);
    INSERT INTO faro_application_write.receipts VALUES (p_request_id, command, receipt);
    RETURN receipt;
END
$$;

CREATE FUNCTION faro_application_write.set_application_status(
    p_request_id uuid, p_application_id uuid, p_expected_version bigint, p_status text
)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    target_status text;
    command jsonb;
    receipt jsonb;
    old_status text;
    old_version bigint;
    new_version bigint;
BEGIN
    IF p_application_id IS NULL OR p_expected_version IS NULL OR p_expected_version < 1 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Application ID and positive expected version are required';
    END IF;
    target_status := faro_application_write.canonical_status(p_status);
    command := jsonb_build_object('operation', 'set_status', 'application_id', p_application_id,
        'expected_version', p_expected_version, 'status', target_status);
    receipt := faro_application_write.replay(p_request_id, command);
    IF receipt IS NOT NULL THEN
        RETURN receipt;
    END IF;

    SELECT status, version INTO old_status, old_version
        FROM faro.applications WHERE id = p_application_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'Faro application not found';
    END IF;
    IF old_version <> p_expected_version THEN
        RAISE EXCEPTION USING ERRCODE = 'FW001', MESSAGE = 'Faro application version conflict',
            DETAIL = jsonb_build_object('status', old_status, 'version', old_version)::text;
    END IF;
    IF old_status = target_status THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Choose a different Faro application status';
    END IF;

    UPDATE faro.applications SET status = target_status, version = version + 1
        WHERE id = p_application_id RETURNING version INTO STRICT new_version;
    receipt := jsonb_build_object('request_id', p_request_id, 'operation', 'set_status',
        'application_id', p_application_id, 'previous_status', old_status, 'status', target_status,
        'version', new_version);
    INSERT INTO faro_application_write.receipts VALUES (p_request_id, command, receipt);
    RETURN receipt;
END
$$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA faro_application_write FROM PUBLIC, anon, authenticated, service_role;
ALTER FUNCTION faro_application_write.canonical_status(text) OWNER TO faro_application_definer;
ALTER FUNCTION faro_application_write.replay(uuid, jsonb) OWNER TO faro_application_definer;
ALTER FUNCTION faro_application_write.record_application(uuid, uuid, date) OWNER TO faro_application_definer;
ALTER FUNCTION faro_application_write.set_application_status(uuid, uuid, bigint, text) OWNER TO faro_application_definer;
REVOKE CREATE ON SCHEMA faro_application_write FROM faro_application_definer;

GRANT USAGE ON SCHEMA faro_application_write TO faro_application_writer;
GRANT EXECUTE ON FUNCTION faro_application_write.record_application(uuid, uuid, date),
    faro_application_write.set_application_status(uuid, uuid, bigint, text) TO faro_application_writer;

COMMIT;
