CREATE TABLE IF NOT EXISTS labs (
    id text PRIMARY KEY, generation text NOT NULL, version text NOT NULL,
    offset_seconds int NOT NULL DEFAULT 0,
    soap_mode text NOT NULL DEFAULT 'allow', notify_mode text NOT NULL DEFAULT 'normal',
    history_paused boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS users (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    login text NOT NULL, name text NOT NULL, role text NOT NULL,
    phone text NOT NULL, password_hash text NOT NULL, blocked boolean NOT NULL DEFAULT false,
    channels text[] NOT NULL DEFAULT '{email}',
    single_limit bigint NOT NULL DEFAULT 10000000,
    daily_limit bigint NOT NULL DEFAULT 30000000,
    auth_epoch int NOT NULL DEFAULT 0, failures int NOT NULL DEFAULT 0, locked_until timestamptz,
    PRIMARY KEY (lab_id,login), UNIQUE(lab_id,phone)
);
CREATE TABLE IF NOT EXISTS accounts (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    id text NOT NULL, owner text NOT NULL, title text NOT NULL,
    balance bigint NOT NULL CHECK (balance >= 0), reserved bigint NOT NULL DEFAULT 0 CHECK (reserved BETWEEN 0 AND balance),
    status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','BLOCKED','CLOSED')),
    PRIMARY KEY (lab_id,id), FOREIGN KEY (lab_id,owner) REFERENCES users(lab_id,login) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS templates (
    lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    id text NOT NULL, owner text NOT NULL, name text NOT NULL,
    recipient text NOT NULL, amount bigint NOT NULL CHECK (amount>0),
    favorite boolean NOT NULL, version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (lab_id,id), FOREIGN KEY (lab_id,owner) REFERENCES users(lab_id,login) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS audit_events (
    id bigserial PRIMARY KEY, lab_id text NOT NULL REFERENCES labs(id) ON DELETE CASCADE,
    trace_id text NOT NULL, action text NOT NULL, detail jsonb NOT NULL,
    created_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_trace ON audit_events(lab_id,trace_id,id);
CREATE INDEX IF NOT EXISTS audit_lab ON audit_events(lab_id,id DESC);
