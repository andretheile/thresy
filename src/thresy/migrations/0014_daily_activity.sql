-- 0014_daily_activity: Garmin's daily summary as typed columns, one row per calendar day
-- (docs/analysis/recovery.md, "day"): steps, active time, intensity minutes, floors, active
-- calories, stress and Body Battery. No raw JSON.
--
-- Which day a row describes. wellness_daily has one row per wake date. The sync stores in it the
-- daily summary Garmin returns for that same date (get_stats(wake_date), passes.py "Wellness";
-- thresy.store.wellness_row refuses a summary whose calendarDate is another day). So the
-- raw_stats of the row with wake date D are the summary of calendar day D, from midnight to
-- midnight: the part of the night to D after midnight and the day after it, not the evening
-- before that night. `day` is that calendar day. The night to D shares the row; the summary
-- counts only its sleep after midnight (bb_charged includes it; bb_at_wake is Body Battery on
-- waking on D).
--
-- Values: every column is read from raw_stats with the JSON helpers of 0012 (a value of another
-- JSON type is NULL), except `steps`, which is wellness_daily.steps (totalSteps, else the sum of
-- the 15-minute step intervals; it never decreases, thresy.store). A missing key is NULL. Garmin
-- sends negative numbers (-1, -2) for "no data" in its stress fields; every negative value is
-- NULL here (thresy_jnonneg). Durations are Garmin's seconds as minutes (one decimal).
--
-- Field names and units were checked against real get_stats payloads: activeSeconds,
-- highlyActiveSeconds, sedentarySeconds and sleepingSeconds are disjoint and add up to the day's
-- durationInMilliseconds; the six stress durations (rest, activity, uncategorized, low, medium,
-- high) add up to totalStressDuration, in seconds; floorsAscended is floorsAscendedInMeters /
-- 3.048 (a fraction).
--
-- intensity_min is moderate + 2 x vigorous minutes, the way Garmin counts intensity minutes
-- towards the weekly goal ("Your total vigorous intensity minutes are doubled when added",
-- Garmin fenix 5/5S owner's manual, "Intensity Minutes").
--
-- Privileges follow the roles contract: coach_ro and coach_agent read the view through the
-- default privileges of 0001_init and 0002_agent_role (none needed for a plain role that owns
-- one schema); the function is executable by PUBLIC.

-- A JSON number that is not negative, else NULL (Garmin's -1 and -2 mean "no data").
CREATE FUNCTION thresy_jnonneg(j jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN jsonb_typeof(j) = 'number' AND j::double precision >= 0
              THEN j::double precision END
$$;

CREATE VIEW daily_activity AS
WITH s AS (
  SELECT w.wake_date,
         w.steps,
         w.stress_avg,
         w.body_battery_charged,
         thresy_jnonneg(w.raw_stats -> 'dailyStepGoal') AS step_goal,
         thresy_jnonneg(w.raw_stats -> 'activeSeconds') AS active_s,
         thresy_jnonneg(w.raw_stats -> 'highlyActiveSeconds') AS highly_active_s,
         thresy_jnonneg(w.raw_stats -> 'sedentarySeconds') AS sedentary_s,
         thresy_jnonneg(w.raw_stats -> 'moderateIntensityMinutes') AS moderate_min,
         thresy_jnonneg(w.raw_stats -> 'vigorousIntensityMinutes') AS vigorous_min,
         thresy_jnonneg(w.raw_stats -> 'floorsAscended') AS floors,
         thresy_jnonneg(w.raw_stats -> 'activeKilocalories') AS active_kcal,
         thresy_jnonneg(w.raw_stats -> 'averageStressLevel') AS stress_avg_raw,
         thresy_jnonneg(w.raw_stats -> 'maxStressLevel') AS stress_max,
         thresy_jnonneg(w.raw_stats -> 'restStressDuration') AS stress_rest_s,
         thresy_jnonneg(w.raw_stats -> 'lowStressDuration') AS stress_low_s,
         thresy_jnonneg(w.raw_stats -> 'mediumStressDuration') AS stress_medium_s,
         thresy_jnonneg(w.raw_stats -> 'highStressDuration') AS stress_high_s,
         thresy_jnonneg(w.raw_stats -> 'bodyBatteryAtWakeTime') AS bb_at_wake,
         thresy_jnonneg(w.raw_stats -> 'bodyBatteryHighestValue') AS bb_high,
         thresy_jnonneg(w.raw_stats -> 'bodyBatteryLowestValue') AS bb_low,
         thresy_jnonneg(w.raw_stats -> 'bodyBatteryChargedValue') AS bb_charged,
         thresy_jnonneg(w.raw_stats -> 'bodyBatteryDrainedValue') AS bb_drained
    FROM wellness_daily w
)
SELECT wake_date AS day,
       CASE WHEN steps >= 0 THEN steps END AS steps,
       round(step_goal)::integer AS step_goal,
       round((active_s / 60)::numeric, 1)::real AS active_min,
       round((highly_active_s / 60)::numeric, 1)::real AS highly_active_min,
       round((sedentary_s / 60)::numeric, 1)::real AS sedentary_min,
       round(moderate_min)::integer AS moderate_intensity_min,
       round(vigorous_min)::integer AS vigorous_intensity_min,
       round(moderate_min + 2 * vigorous_min)::integer AS intensity_min,
       round(floors::numeric, 1)::real AS floors_up,
       round(active_kcal)::integer AS active_kcal,
       round(coalesce(stress_avg_raw, CASE WHEN stress_avg >= 0 THEN stress_avg END))::smallint
         AS stress_avg,
       round(stress_max)::smallint AS stress_max,
       round((stress_rest_s / 60)::numeric, 1)::real AS stress_rest_min,
       round((stress_low_s / 60)::numeric, 1)::real AS stress_low_min,
       round((stress_medium_s / 60)::numeric, 1)::real AS stress_medium_min,
       round((stress_high_s / 60)::numeric, 1)::real AS stress_high_min,
       round(bb_at_wake)::smallint AS bb_at_wake,
       round(bb_high)::smallint AS bb_high,
       round(bb_low)::smallint AS bb_low,
       round(coalesce(bb_charged, CASE WHEN body_battery_charged >= 0 THEN body_battery_charged END))
         ::smallint AS bb_charged,
       round(bb_drained)::smallint AS bb_drained
  FROM s;

COMMENT ON VIEW daily_activity IS
  'Garmin''s daily summary per calendar day: steps, active time, intensity minutes, floors,'
  ' active calories, stress, Body Battery. day = wellness_daily.wake_date, whose raw_stats are'
  ' the summary of that calendar day; negative values (no data) are NULL'
  ' (docs/analysis/recovery.md, day).';
COMMENT ON COLUMN daily_activity.day IS
  'The calendar day (the athlete''s local date) the summary describes; = wellness_daily.wake_date.';
COMMENT ON COLUMN daily_activity.steps IS
  'Steps of the day, activities included (wellness_daily.steps; today''s count is partial).';
COMMENT ON COLUMN daily_activity.step_goal IS 'Garmin''s step goal of the day (dailyStepGoal).';
COMMENT ON COLUMN daily_activity.active_min IS
  'Minutes active but not highly active (activeSeconds / 60); active, highly active, sedentary'
  ' and sleeping time add up to the day.';
COMMENT ON COLUMN daily_activity.highly_active_min IS
  'Minutes highly active (highlyActiveSeconds / 60); not part of active_min.';
COMMENT ON COLUMN daily_activity.sedentary_min IS 'Minutes sedentary (sedentarySeconds / 60).';
COMMENT ON COLUMN daily_activity.moderate_intensity_min IS
  'Garmin''s moderate intensity minutes of the day (moderateIntensityMinutes).';
COMMENT ON COLUMN daily_activity.vigorous_intensity_min IS
  'Garmin''s vigorous intensity minutes of the day (vigorousIntensityMinutes).';
COMMENT ON COLUMN daily_activity.intensity_min IS
  'Intensity minutes as Garmin counts them towards the weekly goal: moderate + 2 x vigorous.';
COMMENT ON COLUMN daily_activity.floors_up IS
  'Floors climbed (floorsAscended: metres climbed / 3.048, a fraction).';
COMMENT ON COLUMN daily_activity.active_kcal IS
  'Active kilocalories (activeKilocalories): Garmin''s estimate beyond the resting rate.';
COMMENT ON COLUMN daily_activity.stress_avg IS
  'Garmin''s average stress level of the day, 0-100 (averageStressLevel).';
COMMENT ON COLUMN daily_activity.stress_max IS
  'Garmin''s highest stress level of the day, 0-100 (maxStressLevel).';
COMMENT ON COLUMN daily_activity.stress_rest_min IS
  'Minutes at rest by Garmin''s stress level (restStressDuration / 60; level 0-25).';
COMMENT ON COLUMN daily_activity.stress_low_min IS
  'Minutes of low stress (lowStressDuration / 60; level 26-50).';
COMMENT ON COLUMN daily_activity.stress_medium_min IS
  'Minutes of medium stress (mediumStressDuration / 60; level 51-75).';
COMMENT ON COLUMN daily_activity.stress_high_min IS
  'Minutes of high stress (highStressDuration / 60; level 76-100).';
COMMENT ON COLUMN daily_activity.bb_at_wake IS
  'Body Battery when the athlete woke on this day (bodyBatteryAtWakeTime), 0-100.';
COMMENT ON COLUMN daily_activity.bb_high IS
  'Highest Body Battery of the day (bodyBatteryHighestValue).';
COMMENT ON COLUMN daily_activity.bb_low IS
  'Lowest Body Battery of the day (bodyBatteryLowestValue); 0-25 is Garmin''s low band.';
COMMENT ON COLUMN daily_activity.bb_charged IS
  'Body Battery charged during the day, sleep after midnight included (bodyBatteryChargedValue).';
COMMENT ON COLUMN daily_activity.bb_drained IS
  'Body Battery drained during the day (bodyBatteryDrainedValue).';
