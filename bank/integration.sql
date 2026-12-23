CREATE TABLE IF NOT EXISTS integration_deliveries (
    id text PRIMARY KEY,
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    generation text NOT NULL,
    event_id text NOT NULL,
    transfer_id text NOT NULL,
    snapshot jsonb NOT NULL,
    history_only boolean NOT NULL DEFAULT false,
    published boolean NOT NULL DEFAULT false,
    received boolean NOT NULL DEFAULT false,
    history_done boolean NOT NULL DEFAULT false,
    notifications_done boolean NOT NULL DEFAULT false,
    attempts integer NOT NULL DEFAULT 0,
    retry_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS integration_publish_pending ON integration_deliveries (id) WHERE NOT published;
CREATE INDEX IF NOT EXISTS integration_process_pending ON integration_deliveries (history_only, retry_at, id)
    WHERE received AND (NOT history_done OR NOT notifications_done);
CREATE INDEX IF NOT EXISTS integration_delivery_transfer ON integration_deliveries (lab_id, transfer_id);

CREATE TABLE IF NOT EXISTS integration_history (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    transfer_id text NOT NULL,
    snapshot jsonb NOT NULL,
    PRIMARY KEY (lab_id, transfer_id)
);

CREATE TABLE IF NOT EXISTS integration_notifications (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    id text NOT NULL,
    owner text NOT NULL,
    transfer_id text NOT NULL,
    channel text NOT NULL,
    message text NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (lab_id, id)
);
CREATE INDEX IF NOT EXISTS integration_notification_feed
    ON integration_notifications (lab_id, owner, created_at DESC, id);
