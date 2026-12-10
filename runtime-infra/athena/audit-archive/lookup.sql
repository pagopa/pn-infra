-- Run in Athena (UTC). Substitute an authorised synthetic identifier and date window.
-- Keep predicates on dt: it is the projected partition, not a timestamp column.
SELECT event_time, aud_type, tier, iun, uid, file_parquet
FROM audit_archive.v_audit
WHERE iun = '<IUN>' AND dt BETWEEN '<YYYY-MM-DD>' AND '<YYYY-MM-DD>'
ORDER BY event_time;

SELECT event_time, aud_type, tier, iun, uid, file_parquet
FROM audit_archive.v_audit
WHERE uid = '<UID>' AND dt BETWEEN '<YYYY-MM-DD>' AND '<YYYY-MM-DD>'
ORDER BY event_time;
