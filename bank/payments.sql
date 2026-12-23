CREATE TABLE IF NOT EXISTS transfers (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    id text NOT NULL,
    trace_id text NOT NULL,
    owner text NOT NULL,
    sender text NOT NULL,
    recipient text NOT NULL,
    amount bigint NOT NULL CHECK (amount > 0),
    fee bigint NOT NULL CHECK (fee >= 0),
    status text NOT NULL CHECK (status IN (
        'PENDING_CONFIRMATION', 'RESERVED', 'COMPLETED', 'CANCELLED',
        'FAILED', 'EXPIRED', 'REJECTED'
    )),
    created_at timestamptz NOT NULL,
    scheduled_at timestamptz,
    expires_at timestamptz NOT NULL,
    reason text,
    idempotency_key text,
    request_recipient text,
    PRIMARY KEY (lab_id, id),
    UNIQUE (lab_id, owner, idempotency_key)
);

CREATE INDEX IF NOT EXISTS transfers_owner_created_idx ON transfers (lab_id, owner, created_at DESC);
CREATE INDEX IF NOT EXISTS transfers_recipient_created_idx ON transfers (lab_id, recipient, created_at DESC);
CREATE INDEX IF NOT EXISTS transfers_open_idx ON transfers (lab_id, status, expires_at, scheduled_at)
    WHERE status IN ('PENDING_CONFIRMATION', 'RESERVED');

CREATE TABLE IF NOT EXISTS ledger_entries (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    transfer_id text NOT NULL,
    entry_type text NOT NULL CHECK (entry_type IN ('DEBIT', 'CREDIT', 'FEE')),
    account_id text,
    delta bigint NOT NULL CHECK (delta <> 0),
    trace_id text NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (lab_id, transfer_id, entry_type),
    FOREIGN KEY (lab_id, transfer_id) REFERENCES transfers(lab_id, id) ON DELETE CASCADE,
    CHECK (
        (entry_type = 'DEBIT' AND account_id IS NOT NULL AND delta < 0)
        OR (entry_type = 'CREDIT' AND account_id IS NOT NULL AND delta > 0)
        OR (entry_type = 'FEE' AND account_id IS NULL AND delta > 0)
    )
);
