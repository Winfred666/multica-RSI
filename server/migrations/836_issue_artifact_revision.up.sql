-- Only explicitly published issue artifacts have a revision. Refreshing the
-- diagram (including its first publication) must not start a subscribed agent.
ALTER TABLE attachment ADD COLUMN artifact_revision bigint, ADD COLUMN artifact_key text;

DROP TRIGGER capture_attachment_wakeup ON attachment;
CREATE TRIGGER capture_attachment_wakeup
AFTER INSERT OR UPDATE OF issue_id, comment_id ON attachment
FOR EACH ROW WHEN (NEW.artifact_revision IS NULL)
EXECUTE FUNCTION capture_attachment_wakeup();
CREATE TRIGGER capture_attachment_delete_wakeup
AFTER DELETE ON attachment
FOR EACH ROW WHEN (OLD.artifact_revision IS NULL)
EXECUTE FUNCTION capture_attachment_wakeup();
