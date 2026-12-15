"""create experiment tables (Milestone 7)

Revision ID: a7e1c9d4b2f0
Revises: 2b7c1a9f4e6d
"""
from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7e1c9d4b2f0"
down_revision: Union[str, Sequence[str], None] = "2b7c1a9f4e6d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
STR = sqlmodel.sql.sqltypes.AutoString


def upgrade() -> None:
    op.create_table(
        "experiment",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", STR(), nullable=False),
        sa.Column("description", STR(), nullable=False),
        sa.Column("active_definition_version_id", sa.Integer(), nullable=True),
        sa.Column("deleted_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        # FK to experiment_definition_version added below (circular reference).
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_experiment_name"), "experiment", ["name"], unique=True)
    op.create_table(
        "experiment_member",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("experiment_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", STR(), nullable=False),
        sa.Column("notify_email", sa.Boolean(), nullable=False),
        sa.Column("webhook_url", STR(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiment.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("experiment_id", "user_id", name="uq_experiment_member"),
    )
    op.create_index(op.f("ix_experiment_member_experiment_id"), "experiment_member", ["experiment_id"])
    op.create_index(op.f("ix_experiment_member_user_id"), "experiment_member", ["user_id"])
    op.create_table(
        "experiment_definition_version",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("experiment_id", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("source_py", sa.Text(), nullable=False),
        sa.Column("canonical_json", JSONB, nullable=True),
        sa.Column("content_hash", STR(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiment.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("experiment_id", "version_number", name="uq_definition_version"),
    )
    op.create_index(op.f("ix_experiment_definition_version_experiment_id"), "experiment_definition_version", ["experiment_id"])
    op.create_foreign_key(
        "fk_experiment_active_definition_version", "experiment", "experiment_definition_version",
        ["active_definition_version_id"], ["id"],
    )
    op.create_table(
        "workflow_definition",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("experiment_id", sa.Integer(), nullable=False),
        sa.Column("name", STR(), nullable=False),
        sa.Column("tasks_json", JSONB, nullable=True),
        sa.Column("trip_policy_json", JSONB, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiment.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_definition_experiment_id"), "workflow_definition", ["experiment_id"])
    op.create_table(
        "experiment_schedule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_id", sa.Integer(), nullable=False),
        sa.Column("name", STR(), nullable=False),
        sa.Column("trigger_type", STR(), nullable=False),
        sa.Column("trigger_expr", STR(), nullable=False),
        sa.Column("missed_policy", STR(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_run_at", TS, nullable=True),
        sa.Column("next_run_at", TS, nullable=True),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_definition.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_experiment_schedule_workflow_id"), "experiment_schedule", ["workflow_id"])
    op.create_table(
        "workflow_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("experiment_id", sa.Integer(), nullable=True),
        sa.Column("workflow_id", sa.Integer(), nullable=True),
        sa.Column("definition_version_id", sa.Integer(), nullable=True),
        sa.Column("status", STR(), nullable=False),
        sa.Column("trigger_source", STR(), nullable=False),
        sa.Column("data_path", STR(), nullable=True),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("stopped_at", TS, nullable=True),
        sa.Column("error", STR(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.ForeignKeyConstraint(["definition_version_id"], ["experiment_definition_version.id"]),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiment.id"]),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_definition.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_workflow_run_experiment_id"), "workflow_run", ["experiment_id"])
    op.create_index(op.f("ix_workflow_run_workflow_id"), "workflow_run", ["workflow_id"])
    op.create_index(op.f("ix_workflow_run_status"), "workflow_run", ["status"])
    op.create_table(
        "task_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_run_id", sa.Integer(), nullable=False),
        sa.Column("task_index", sa.Integer(), nullable=False),
        sa.Column("task_type", STR(), nullable=False),
        sa.Column("params_json", JSONB, nullable=True),
        sa.Column("status", STR(), nullable=False),
        sa.Column("data_path", STR(), nullable=True),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("stopped_at", TS, nullable=True),
        sa.Column("error", STR(), nullable=True),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_run.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_task_run_workflow_run_id"), "task_run", ["workflow_run_id"])
    op.create_index(op.f("ix_task_run_status"), "task_run", ["status"])
    op.create_table(
        "calibration_artifact",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_run_id", sa.Integer(), nullable=True),
        sa.Column("task_run_id", sa.Integer(), nullable=True),
        sa.Column("experiment_id", sa.Integer(), nullable=True),
        sa.Column("detector_id", sa.Integer(), nullable=True),
        sa.Column("kind", STR(), nullable=False),
        sa.Column("status", STR(), nullable=False),
        sa.Column("metrics_json", JSONB, nullable=True),
        sa.Column("proposed_changes_json", JSONB, nullable=True),
        sa.Column("source_data_path", STR(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("reviewed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", TS, nullable=True),
        sa.ForeignKeyConstraint(["detector_id"], ["detector.id"]),
        sa.ForeignKeyConstraint(["experiment_id"], ["experiment.id"]),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_run.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_calibration_artifact_workflow_run_id"), "calibration_artifact", ["workflow_run_id"])
    op.create_index(op.f("ix_calibration_artifact_task_run_id"), "calibration_artifact", ["task_run_id"])
    op.create_index(op.f("ix_calibration_artifact_experiment_id"), "calibration_artifact", ["experiment_id"])
    op.create_index(op.f("ix_calibration_artifact_detector_id"), "calibration_artifact", ["detector_id"])
    op.create_index(op.f("ix_calibration_artifact_status"), "calibration_artifact", ["status"])
    op.create_table(
        "hv_adjustment_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_run_id", sa.Integer(), nullable=True),
        sa.Column("task_run_id", sa.Integer(), nullable=True),
        sa.Column("timestamp", TS, nullable=False),
        sa.Column("detector", STR(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=True),
        sa.Column("channel_label", STR(), nullable=False),
        sa.Column("ps_id", sa.Integer(), nullable=True),
        sa.Column("slot", sa.Integer(), nullable=True),
        sa.Column("channel", sa.Integer(), nullable=True),
        sa.Column("sensor_inputs_json", JSONB, nullable=True),
        sa.Column("v_working", sa.Float(), nullable=True),
        sa.Column("v_raw", sa.Float(), nullable=True),
        sa.Column("v_target", sa.Float(), nullable=True),
        sa.Column("vset_before", sa.Float(), nullable=True),
        sa.Column("vset_after", sa.Float(), nullable=True),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("applied", sa.Boolean(), nullable=False),
        sa.Column("clamped", sa.Boolean(), nullable=False),
        sa.Column("status", STR(), nullable=False),
        sa.Column("reason", STR(), nullable=False),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_run.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_hv_adjustment_log_workflow_run_id"), "hv_adjustment_log", ["workflow_run_id"])
    op.create_index(op.f("ix_hv_adjustment_log_task_run_id"), "hv_adjustment_log", ["task_run_id"])
    op.create_index(op.f("ix_hv_adjustment_log_timestamp"), "hv_adjustment_log", ["timestamp"])
    op.create_table(
        "analysis_job",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workflow_run_id", sa.Integer(), nullable=True),
        sa.Column("task_run_id", sa.Integer(), nullable=True),
        sa.Column("script_name", STR(), nullable=False),
        sa.Column("params_json", JSONB, nullable=True),
        sa.Column("status", STR(), nullable=False),
        sa.Column("result_json", JSONB, nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_run.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_analysis_job_status"), "analysis_job", ["status"])


def downgrade() -> None:
    op.drop_constraint("fk_experiment_active_definition_version", "experiment", type_="foreignkey")
    op.drop_table("analysis_job")
    op.drop_table("hv_adjustment_log")
    op.drop_table("calibration_artifact")
    op.drop_table("task_run")
    op.drop_table("workflow_run")
    op.drop_table("experiment_schedule")
    op.drop_table("workflow_definition")
    op.drop_table("experiment_definition_version")
    op.drop_table("experiment_member")
    op.drop_table("experiment")
