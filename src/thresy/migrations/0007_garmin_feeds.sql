-- 0007_garmin_feeds: raw payloads of the further Garmin feeds (thresy.garmin.feeds).
--
-- Raw first, typed later: every payload is stored as Garmin sent it, minus identity fields
-- (names, email addresses, profile images, home and travel locations, serial numbers), so
-- typed columns or views can be added once real payloads have been inspected. Writes go through
-- thresy.store (upsert_garmin_payload); empty answers are never stored and never overwrite a
-- stored payload. Privileges follow the roles contract: coach_ro and coach_agent get SELECT
-- through the default privileges of 0001_init and 0002_agent_role, nothing else.

CREATE TABLE garmin_payloads (
  feed        text NOT NULL,            -- registry name, e.g. 'training_status', or '<feed>_history'
  key         text NOT NULL,            -- ISO date (day feeds), activity id (activity feeds),
                                        -- 'current' (profile feeds), '<start>/<end>' (history chunks)
  day         date,                     -- day feeds: the day; history chunks: the first day
  activity_id bigint REFERENCES activities(id) ON DELETE CASCADE,  -- activity feeds
  raw         jsonb NOT NULL,
  fetched_at  timestamptz NOT NULL DEFAULT now(),   -- last successful fetch
  changed_at  timestamptz NOT NULL DEFAULT now(),   -- last time raw differed
  PRIMARY KEY (feed, key)
);
CREATE INDEX garmin_payloads_feed_day_idx ON garmin_payloads (feed, day);
CREATE INDEX garmin_payloads_activity_id_idx ON garmin_payloads (activity_id)
  WHERE activity_id IS NOT NULL;
