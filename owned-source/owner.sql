-- Applied after the byte-preserved canonical writer and next-action extension.
CREATE SCHEMA career_owner_meta AUTHORIZATION __OWNER__;
CREATE TABLE career_owner_meta.instance (
  singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
  source_id uuid NOT NULL, instance_id uuid NOT NULL, owner_uid bigint NOT NULL,
  initialization_intent text NOT NULL CHECK(initialization_intent='new_empty_owner_private_instance'),
  cluster_system_identifier text NOT NULL, database_name text NOT NULL,
  code_sha256 text NOT NULL CHECK(code_sha256 ~ '^[a-f0-9]{64}$'),
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE career_owner_meta.instance OWNER TO __OWNER__;
ALTER TABLE career_owner_meta.instance ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON SCHEMA career_owner_meta FROM PUBLIC;
REVOKE ALL ON career_owner_meta.instance FROM PUBLIC;
GRANT USAGE ON SCHEMA faro, career_owner_meta TO __READER__;
GRANT USAGE ON SCHEMA career_owner_meta TO __WRITER__;
GRANT SELECT ON career_owner_meta.instance TO __READER__,__WRITER__;
GRANT SELECT(id,opportunity_id,status,version,applied_at,next_followup_at,next_action)
  ON faro.applications TO __READER__;
GRANT SELECT(id,company,title,country,city) ON faro.opportunities TO __READER__;
CREATE POLICY owner_source_identity_read ON career_owner_meta.instance
  FOR SELECT TO __READER__,__WRITER__ USING(true);
CREATE POLICY owner_source_applications_read ON faro.applications
  FOR SELECT TO __READER__ USING(true);
CREATE POLICY owner_source_opportunities_read ON faro.opportunities
  FOR SELECT TO __READER__ USING(true);
ALTER ROLE __READER__ SET default_transaction_read_only=on;
ALTER ROLE __READER__ SET default_transaction_isolation='repeatable read';

CREATE SCHEMA career_owner_write AUTHORIZATION __OWNER__;
CREATE TABLE career_owner_write.capture_intents (
  request_id uuid PRIMARY KEY, command jsonb NOT NULL, receipt jsonb NOT NULL
);
ALTER TABLE career_owner_write.capture_intents OWNER TO __OWNER__;
REVOKE ALL ON SCHEMA career_owner_write FROM PUBLIC;
REVOKE ALL ON career_owner_write.capture_intents FROM PUBLIC;
GRANT USAGE,CREATE ON SCHEMA career_owner_write TO faro_application_definer;
GRANT SELECT,INSERT ON career_owner_write.capture_intents TO faro_application_definer;
GRANT SELECT(id),INSERT(source,company,title,country,city)
  ON faro.opportunities TO faro_application_definer;
CREATE POLICY owner_capture_opportunity_insert ON faro.opportunities
  FOR INSERT TO faro_application_definer WITH CHECK(true);
CREATE POLICY owner_capture_opportunity_read ON faro.opportunities
  FOR SELECT TO faro_application_definer USING(true);

CREATE FUNCTION career_owner_write.capture_application(p_request_id uuid,p_payload jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE previous_command jsonb; previous_receipt jsonb; opportunity uuid;
  result jsonb; applied date; item text; field text;
BEGIN
  IF p_request_id IS NULL OR p_payload IS NULL OR jsonb_typeof(p_payload)<>'object'
    OR (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(p_payload) AS k)
       IS DISTINCT FROM ARRAY['appliedOn','city','company','country','title']::text[] THEN
    RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Invalid manual capture';
  END IF;
  FOREACH field IN ARRAY ARRAY['company','title','country','city'] LOOP
    item:=p_payload->>field;
    IF jsonb_typeof(p_payload->field) NOT IN ('string','null')
      OR (field IN ('company','title') AND item IS NULL)
      OR (item IS NOT NULL AND (length(item)<1 OR length(item)>CASE WHEN field='company' THEN 180 ELSE 300 END
        OR item<>btrim(item) OR item ~ '[[:cntrl:]]')) THEN
      RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Invalid manual capture text';
    END IF;
  END LOOP;
  IF jsonb_typeof(p_payload->'appliedOn') NOT IN ('string','null')
    OR (p_payload->>'appliedOn' IS NOT NULL AND p_payload->>'appliedOn' !~ '^\d{4}-\d{2}-\d{2}$') THEN
    RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Invalid manual capture date';
  END IF;
  applied:=(p_payload->>'appliedOn')::date;
  IF applied IS NOT NULL AND (NOT isfinite(applied) OR applied<DATE '0001-01-01' OR applied>DATE '9999-12-31') THEN
    RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Invalid manual capture date';
  END IF;
  IF current_setting('transaction_isolation')<>'read committed' THEN
    RAISE EXCEPTION USING ERRCODE='25000',MESSAGE='Manual capture requires READ COMMITTED';
  END IF;
  -- The same lock namespace as the canonical writer serializes cross-operation replay.
  PERFORM pg_advisory_xact_lock(hashtextextended(p_request_id::text,164337125));
  SELECT command,receipt INTO previous_command,previous_receipt
    FROM career_owner_write.capture_intents WHERE request_id=p_request_id;
  IF FOUND THEN
    IF previous_command<>p_payload THEN
      RAISE EXCEPTION USING ERRCODE='FW002',MESSAGE='Request ID belongs to another capture';
    END IF;
    RETURN previous_receipt;
  END IF;
  IF EXISTS(SELECT 1 FROM faro_application_write.receipts WHERE request_id=p_request_id) THEN
    RAISE EXCEPTION USING ERRCODE='FW002',MESSAGE='Request ID belongs to another operation';
  END IF;
  INSERT INTO faro.opportunities(source,company,title,country,city)
    VALUES('manual',p_payload->>'company',p_payload->>'title',p_payload->>'country',p_payload->>'city')
    RETURNING id INTO opportunity;
  result:=faro_application_write.record_application(p_request_id,opportunity,applied);
  INSERT INTO career_owner_write.capture_intents VALUES(p_request_id,p_payload,result);
  RETURN result;
END $$;
REVOKE ALL ON FUNCTION career_owner_write.capture_application(uuid,jsonb) FROM PUBLIC;
ALTER FUNCTION career_owner_write.capture_application(uuid,jsonb) OWNER TO faro_application_definer;
REVOKE CREATE ON SCHEMA career_owner_write FROM faro_application_definer;
GRANT USAGE ON SCHEMA career_owner_write,faro_application_write TO __WRITER__;
GRANT EXECUTE ON FUNCTION career_owner_write.capture_application(uuid,jsonb),
  faro_application_write.set_application_status(uuid,uuid,bigint,text),
  faro_application_write.set_next_action(uuid,uuid,bigint,text,date) TO __WRITER__;
-- Neither login receives membership in the definer or any writer group.
ALTER SCHEMA faro_application_write OWNER TO __OWNER__;
ALTER TABLE faro_application_write.receipts OWNER TO __OWNER__;
