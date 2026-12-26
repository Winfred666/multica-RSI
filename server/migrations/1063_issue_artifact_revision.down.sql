DROP TRIGGER capture_attachment_delete_wakeup ON attachment;
DROP TRIGGER capture_attachment_wakeup ON attachment;
CREATE TRIGGER capture_attachment_wakeup
AFTER INSERT OR UPDATE OF issue_id, comment_id OR DELETE ON attachment
FOR EACH ROW EXECUTE FUNCTION capture_attachment_wakeup();
ALTER TABLE attachment DROP COLUMN artifact_revision, DROP COLUMN artifact_key;
