-- Empty, source-compatible Career base. No fixture catalogue or business seed.
-- The two relations preserve the applicable 035 foundation column contracts.
CREATE SCHEMA faro AUTHORIZATION __OWNER__;
REVOKE ALL ON SCHEMA faro FROM PUBLIC;
CREATE TABLE faro.opportunities (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source text, company text NOT NULL, title text, role_dir text,
  country text, city text, modality text, pay text, visa_note text, url text,
  status text NOT NULL DEFAULT 'found', score numeric, score_notes text,
  found_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(), notes text
);
CREATE TABLE faro.applications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  opportunity_id uuid REFERENCES faro.opportunities(id) ON DELETE CASCADE,
  applied_at date, channel text, cv_document_id uuid, cover_document_id uuid,
  status text NOT NULL DEFAULT 'sent', next_followup_at date, notes text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX opportunities_status_idx ON faro.opportunities(status);
CREATE INDEX applications_followup_idx ON faro.applications(next_followup_at)
  WHERE status IN ('sent','ack','oa','interview');
ALTER TABLE faro.opportunities OWNER TO __OWNER__;
ALTER TABLE faro.applications OWNER TO __OWNER__;
ALTER TABLE faro.opportunities ENABLE ROW LEVEL SECURITY;
ALTER TABLE faro.applications ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON ALL TABLES IN SCHEMA faro FROM PUBLIC;
