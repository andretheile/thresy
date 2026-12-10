-- 0005_wellness_view: stable dashboard view over wellness_daily (without raw JSONB payloads).
--
-- Privileges follow the roles contract: coach_ro and coach_agent get SELECT automatically via
-- the default privileges of 0001_init and 0002_agent_role.

CREATE VIEW wellness AS
SELECT w.wake_date,
       w.sleep_score,
       w.sleep_s,
       w.sleep_s / 3600.0 AS sleep_h,
       w.deep_s,
       w.light_s,
       w.rem_s,
       w.awake_s,
       w.sleep_start_utc,
       w.sleep_end_utc,
       w.hrv_night_avg,
       w.hrv_weekly_avg,
       w.hrv_status,
       w.hrv_balanced_low,
       w.hrv_balanced_high,
       w.resting_hr,
       w.steps,
       w.stress_avg,
       w.body_battery_charged,
       w.sleep_synced_at,
       w.updated_at
FROM wellness_daily w;
