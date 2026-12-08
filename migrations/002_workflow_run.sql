CREATE TABLE workflow_runs
(
    run_id UUID PRIMARY KEY,

    validation_id UUID NOT NULL,

    current_stage VARCHAR(100) NOT NULL,

    status VARCHAR(50) NOT NULL,

    workflow_state JSONB NOT NULL,

    created_at TIMESTAMP NOT NULL DEFAULT NOW(),

    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_workflow_runs_validation_id
ON workflow_runs(validation_id);