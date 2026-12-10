-- 0004_gear: gear (shoes, bikes, ...) and their link to activities.
--
-- Mirrors Garmin Connect's gear-service v2 payloads. Raw payloads are kept as jsonb so derived
-- columns can be recomputed. Privileges follow the roles contract: coach_ro and coach_agent get
-- SELECT automatically via the default privileges of 0001_init and 0002_agent_role.

CREATE TABLE gear (
  uuid              text PRIMARY KEY,           -- Garmin gear UUID (dashed in v2)
  name              text,                       -- athlete's display name / nickname
  brand             text,                       -- make / brand
  model             text,                       -- model
  type              text,                       -- e.g. SHOES, BIKE, OTHER
  status            text,                       -- e.g. ACTIVE, RETIRED
  first_use_date    date,
  max_distance_m    double precision,           -- retirement threshold in metres (NULL if none)
  total_distance_m  double precision,           -- Garmin's reported cumulative distance in metres
  total_activities  integer,                    -- Garmin's reported activity count
  notes             text,
  raw               jsonb,                      -- Garmin gear payload
  raw_stats         jsonb,                      -- Garmin gear stats payload
  source            text NOT NULL DEFAULT 'garmin',
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX gear_type_status_idx ON gear (type, status);
CREATE TRIGGER gear_updated_at BEFORE UPDATE ON gear
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE activity_gear (
  activity_id  bigint NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
  gear_uuid    text NOT NULL REFERENCES gear(uuid) ON DELETE CASCADE,
  PRIMARY KEY (activity_id, gear_uuid)
);
CREATE INDEX activity_gear_gear_uuid_idx ON activity_gear (gear_uuid);

-- Stable dashboard view for running/walking shoes, with distances in kilometres.
CREATE VIEW shoes AS
SELECT g.uuid,
       g.name,
       g.brand,
       g.model,
       g.status,
       g.first_use_date,
       g.max_distance_m / 1000.0 AS max_distance_km,
       g.total_distance_m / 1000.0 AS total_distance_km,
       g.total_activities,
       g.notes,
       g.updated_at
FROM gear g
WHERE upper(coalesce(g.type, '')) IN ('SHOES', 'SHOE', 'RUNNING_SHOES');
