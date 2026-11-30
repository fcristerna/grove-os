BEGIN;
CREATE ROLE faro_next_action_writer NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER TABLE faro.applications ADD COLUMN next_action text;
ALTER TABLE faro.applications ADD CONSTRAINT application_next_action_text CHECK
 (next_action IS NULL OR (length(next_action) BETWEEN 1 AND 500 AND next_action=btrim(next_action) AND next_action !~ '[[:cntrl:]]'));
GRANT SELECT (next_action,next_followup_at), UPDATE (next_action,next_followup_at)
 ON faro.applications TO faro_application_definer;
CREATE FUNCTION faro_application_write.set_next_action(
 p_request_id uuid,p_application_id uuid,p_expected_version bigint,p_text text,p_due date
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 command jsonb;receipt jsonb;old_text text;old_due date;old_version bigint;
 current_status text;new_version bigint;
BEGIN
 IF p_application_id IS NULL OR p_expected_version IS NULL OR p_expected_version<1 OR
    (p_text IS NULL AND p_due IS NOT NULL) OR
    (p_text IS NOT NULL AND (length(p_text) NOT BETWEEN 1 AND 500 OR p_text<>btrim(p_text) OR p_text ~ '[[:cntrl:]]')) OR
    (p_due IS NOT NULL AND (NOT isfinite(p_due) OR p_due<DATE '0001-01-01' OR p_due>DATE '9999-12-31')) THEN
  RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Invalid next action';
 END IF;
 command:=jsonb_build_object('operation','set_next_action','application_id',p_application_id,
  'expected_version',p_expected_version,'next_action',p_text,'due_on',p_due);
 receipt:=faro_application_write.replay(p_request_id,command);
 IF receipt IS NOT NULL THEN RETURN receipt;END IF;
 SELECT next_action,next_followup_at,version,status INTO old_text,old_due,old_version,current_status
  FROM faro.applications WHERE id=p_application_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='P0002',MESSAGE='Application unavailable';END IF;
 IF old_version<>p_expected_version THEN
  RAISE EXCEPTION USING ERRCODE='FW001',MESSAGE='Application version conflict';
 END IF;
 IF (p_text IS NULL AND old_text IS NULL) OR (old_text IS NOT DISTINCT FROM p_text AND old_due IS NOT DISTINCT FROM p_due) THEN
  RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Choose a different next action';
 END IF;
 UPDATE faro.applications SET next_action=p_text,next_followup_at=p_due,version=version+1
  WHERE id=p_application_id RETURNING version INTO STRICT new_version;
 receipt:=jsonb_build_object('request_id',p_request_id,'operation','set_next_action','application_id',p_application_id,
  'previous_next_action',old_text,'previous_due_on',old_due,'next_action',p_text,'due_on',p_due,
  'status',current_status,'version',new_version);
 INSERT INTO faro_application_write.receipts VALUES(p_request_id,command,receipt);
 RETURN receipt;
END $$;
REVOKE ALL ON FUNCTION faro_application_write.set_next_action(uuid,uuid,bigint,text,date) FROM PUBLIC,anon,authenticated,service_role,faro_application_writer;
ALTER FUNCTION faro_application_write.set_next_action(uuid,uuid,bigint,text,date) OWNER TO faro_application_definer;
GRANT USAGE ON SCHEMA faro_application_write TO faro_next_action_writer;
GRANT EXECUTE ON FUNCTION faro_application_write.set_next_action(uuid,uuid,bigint,text,date) TO faro_next_action_writer;
COMMIT;
