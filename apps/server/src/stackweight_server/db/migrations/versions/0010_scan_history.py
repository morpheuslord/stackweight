"""Scan history: branches, parent links, tags, events, comparisons, deployments, device sign-in.

Every project gets the protected branch ``main``. Its scans that were read become a straight
line on it in number order, each with the one before as its parent and the newest as the
branch's head. A scan made by editing another one keeps that link (``parent_scan_id``). Scans
that were never read (they failed or still wait) are on ``main`` without a parent.

Old scans get what a list shows from their stored rows: the content id from a hash of the
stack, the deployments from the frameworks it was read as, and the monthly total from the
newest stored baseline evaluation. Users held and the difference to the scan before are worked
out by the ``refresh_history`` job after the upgrade.

Revision ID: 0010
Revises: 0008
Create Date: 2026-12-25 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES = "source IN ('upload', 'agent', 'merge', 'restore')"
_OLD_SOURCES = "source IN ('upload', 'agent')"

_MAIN = """
INSERT INTO branches (id, project_id, name, state, protected, created_at)
SELECT gen_random_uuid(), id, 'main', 'open', true, created_at FROM projects
"""
_SCANS = """
UPDATE scans SET
    branch_id = branches.id,
    message = scans.name
FROM branches WHERE branches.project_id = scans.project_id
"""
_READ = """
UPDATE scans SET
    content_id = encode(sha256(convert_to(scans.id::text || parsed.document::text, 'UTF8')), 'hex'),
    system = jsonb_build_object('deployments', coalesce((
        SELECT jsonb_agg(jsonb_build_object(
            'name', CASE WHEN f.place = 1 THEN 'base' ELSE f.name END,
            'root', '.', 'framework', f.name, 'providers', '[]'::jsonb,
            'platform', NULL, 'role', 'live', 'copy_of', NULL, 'kept_from', NULL
        ) ORDER BY f.place)
        FROM jsonb_array_elements_text(
            CASE
                WHEN jsonb_array_length(coalesce(parsed.document -> 'frameworks', '[]')) > 0
                    THEN parsed.document -> 'frameworks'
                WHEN parsed.document ->> 'stack_kind' = 'mixed'
                    THEN '["terraform", "ansible"]'::jsonb
                ELSE jsonb_build_array(parsed.document ->> 'stack_kind')
            END
        ) WITH ORDINALITY AS f (name, place)
    ), '[]'::jsonb))
FROM parsed_stacks AS parsed WHERE parsed.scan_id = scans.id
"""
_PARENTS = """
INSERT INTO scan_parents (scan_id, position, parent_id)
SELECT id, 0, parent FROM (
    SELECT id, lag(id) OVER (PARTITION BY project_id ORDER BY number) AS parent
    FROM scans WHERE content_id IS NOT NULL
) AS line WHERE parent IS NOT NULL
"""
_HEADS = """
UPDATE branches SET head_scan_id = newest.id
FROM (
    SELECT DISTINCT ON (project_id) project_id, id
    FROM scans WHERE content_id IS NOT NULL ORDER BY project_id, number DESC
) AS newest WHERE newest.project_id = branches.project_id
"""
_FIGURES = """
UPDATE scans SET
    recorded_evaluation_id = latest.id,
    total_usd = latest.total
FROM (
    SELECT DISTINCT ON (scenarios.scan_id) scenarios.scan_id, evaluations.id,
        (evaluations.estimate #>> '{totals,total_usd}')::numeric AS total
    FROM evaluations JOIN scenarios ON scenarios.id = evaluations.scenario_id
    WHERE scenarios.is_baseline
    ORDER BY scenarios.scan_id, evaluations.computed_at DESC
) AS latest WHERE latest.scan_id = scans.id
"""


def upgrade() -> None:
    """Apply this revision."""
    op.create_table('device_sign_ins',
    sa.Column('device_code_hash', sa.String(length=64), nullable=False),
    sa.Column('user_code_hash', sa.String(length=64), nullable=False),
    sa.Column('client_name', sa.String(length=100), nullable=False),
    sa.Column('client_ip', sa.String(length=64), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('approved', sa.Boolean(), nullable=True),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('key_days', sa.Integer(), nullable=True),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_device_sign_ins_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_device_sign_ins')),
    sa.UniqueConstraint('device_code_hash', name=op.f('uq_device_sign_ins_device_code_hash')),
    sa.UniqueConstraint('user_code_hash', name=op.f('uq_device_sign_ins_user_code_hash'))
    )
    op.create_table('branches',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('head_scan_id', sa.Uuid(), nullable=True),
    sa.Column('from_scan_id', sa.Uuid(), nullable=True),
    sa.Column('merged_scan_id', sa.Uuid(), nullable=True),
    sa.Column('state', sa.Enum('open', 'merged', 'closed', name='branch_state', native_enum=False, create_constraint=True, length=32), server_default='open', nullable=False),
    sa.Column('protected', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_branches_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['from_scan_id'], ['scans.id'], name=op.f('fk_branches_from_scan_id_scans'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['head_scan_id'], ['scans.id'], name=op.f('fk_branches_head_scan_id_scans'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['merged_scan_id'], ['scans.id'], name=op.f('fk_branches_merged_scan_id_scans'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_branches_project_id_projects'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_branches')),
    sa.UniqueConstraint('project_id', 'name', name=op.f('uq_branches_project_id_name'))
    )
    op.create_index(op.f('ix_branches_from_scan_id'), 'branches', ['from_scan_id'], unique=False)
    op.create_index(op.f('ix_branches_head_scan_id'), 'branches', ['head_scan_id'], unique=False)
    op.create_index(op.f('ix_branches_merged_scan_id'), 'branches', ['merged_scan_id'], unique=False)
    op.create_table('deployment_settings',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('document', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('updated_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_deployment_settings_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_deployment_settings_updated_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('project_id', name=op.f('pk_deployment_settings'))
    )
    op.create_table('history_events',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('branch_id', sa.Uuid(), nullable=True),
    sa.Column('scan_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Enum('load', 'prices', 'update', 'settings', name='history_event_kind', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('detail', sa.Text(), server_default='', nullable=False),
    sa.Column('by_user_id', sa.Uuid(), nullable=True),
    sa.Column('definition_set_version_id', sa.Uuid(), nullable=True),
    sa.Column('evaluation_id', sa.Uuid(), nullable=True),
    sa.Column('before_usd', sa.Numeric(), nullable=False),
    sa.Column('after_usd', sa.Numeric(), nullable=False),
    sa.Column('holds_before', sa.Float(), nullable=True),
    sa.Column('holds_after', sa.Float(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], name=op.f('fk_history_events_branch_id_branches'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['by_user_id'], ['users.id'], name=op.f('fk_history_events_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['definition_set_version_id'], ['definition_set_versions.id'], name=op.f('fk_history_events_definition_set_version_id_definition_set_versions'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['evaluation_id'], ['evaluations.id'], name=op.f('fk_history_events_evaluation_id_evaluations'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_history_events_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_id'], ['scans.id'], name=op.f('fk_history_events_scan_id_scans'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_history_events'))
    )
    op.create_index(op.f('ix_history_events_branch_id'), 'history_events', ['branch_id'], unique=False)
    op.create_index(op.f('ix_history_events_definition_set_version_id'), 'history_events', ['definition_set_version_id'], unique=False)
    op.create_index(op.f('ix_history_events_evaluation_id'), 'history_events', ['evaluation_id'], unique=False)
    op.create_index('ix_history_events_project_id_at', 'history_events', ['project_id', 'at'], unique=False)
    op.create_index(op.f('ix_history_events_scan_id'), 'history_events', ['scan_id'], unique=False)
    op.create_table('scan_changes',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('key', sa.String(length=64), nullable=False),
    sa.Column('from_scan_id', sa.Uuid(), nullable=False),
    sa.Column('to_scan_id', sa.Uuid(), nullable=False),
    sa.Column('same_inputs', sa.Boolean(), nullable=False),
    sa.Column('status', sa.Enum('queued', 'running', 'done', 'failed', name='change_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['from_scan_id'], ['scans.id'], name=op.f('fk_scan_changes_from_scan_id_scans'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_scan_changes_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['to_scan_id'], ['scans.id'], name=op.f('fk_scan_changes_to_scan_id_scans'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_scan_changes')),
    sa.UniqueConstraint('key', name=op.f('uq_scan_changes_key'))
    )
    op.create_index(op.f('ix_scan_changes_from_scan_id'), 'scan_changes', ['from_scan_id'], unique=False)
    op.create_index(op.f('ix_scan_changes_project_id'), 'scan_changes', ['project_id'], unique=False)
    op.create_index(op.f('ix_scan_changes_to_scan_id'), 'scan_changes', ['to_scan_id'], unique=False)
    op.create_table('scan_parents',
    sa.Column('scan_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('parent_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['parent_id'], ['scans.id'], name=op.f('fk_scan_parents_parent_id_scans'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_id'], ['scans.id'], name=op.f('fk_scan_parents_scan_id_scans'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('scan_id', 'position', name=op.f('pk_scan_parents'))
    )
    op.create_index(op.f('ix_scan_parents_parent_id'), 'scan_parents', ['parent_id'], unique=False)
    op.create_table('scan_tags',
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('scan_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_scan_tags_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_scan_tags_project_id_projects'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_id'], ['scans.id'], name=op.f('fk_scan_tags_scan_id_scans'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_scan_tags')),
    sa.UniqueConstraint('project_id', 'name', name=op.f('uq_scan_tags_project_id_name'))
    )
    op.create_index(op.f('ix_scan_tags_scan_id'), 'scan_tags', ['scan_id'], unique=False)
    op.add_column('agent_keys', sa.Column('user_id', sa.Uuid(), nullable=True))
    op.alter_column('agent_keys', 'project_id',
               existing_type=sa.UUID(),
               nullable=True)
    op.create_index(op.f('ix_agent_keys_user_id'), 'agent_keys', ['user_id'], unique=False)
    op.create_foreign_key(op.f('fk_agent_keys_user_id_users'), 'agent_keys', 'users', ['user_id'], ['id'], ondelete='CASCADE')
    op.add_column('definition_set_versions', sa.Column('created_by_agent_key_id', sa.Uuid(), nullable=True))
    op.add_column('definition_set_versions', sa.Column('message', sa.String(length=500), nullable=True))
    op.add_column('definition_set_versions', sa.Column('branch_id', sa.Uuid(), nullable=True))
    op.add_column('definition_set_versions', sa.Column('shared', sa.Boolean(), server_default=sa.text('true'), nullable=False))
    op.create_index(op.f('ix_definition_set_versions_branch_id'), 'definition_set_versions', ['branch_id'], unique=False)
    op.create_foreign_key(op.f('fk_definition_set_versions_created_by_agent_key_id_agent_keys'), 'definition_set_versions', 'agent_keys', ['created_by_agent_key_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key(op.f('fk_definition_set_versions_branch_id_branches'), 'definition_set_versions', 'branches', ['branch_id'], ['id'], ondelete='SET NULL')
    op.add_column('evaluations', sa.Column('engine_id', sa.String(length=64), nullable=True))
    op.add_column('scans', sa.Column('branch_id', sa.Uuid(), nullable=True))
    op.add_column('scans', sa.Column('message', sa.String(length=500), nullable=True))
    op.add_column('scans', sa.Column('content_id', sa.String(length=64), nullable=True))
    op.add_column('scans', sa.Column('push_digest', sa.String(length=64), nullable=True))
    op.add_column('scans', sa.Column('system', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column('scans', sa.Column('recorded_evaluation_id', sa.Uuid(), nullable=True))
    op.add_column('scans', sa.Column('total_usd', sa.Numeric(), nullable=True))
    op.add_column('scans', sa.Column('holds_users', sa.Float(), nullable=True))
    op.add_column('scans', sa.Column('needs_users', sa.Float(), nullable=True))
    op.add_column('scans', sa.Column('comparison', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_index(op.f('ix_scans_branch_id'), 'scans', ['branch_id'], unique=False)
    op.create_index('ix_scans_project_id_content_id', 'scans', ['project_id', 'content_id'], unique=True)
    op.create_index('ix_scans_project_id_push_digest', 'scans', ['project_id', 'push_digest'], unique=True)
    op.create_index('ix_scans_project_id_created_at', 'scans', ['project_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_scans_recorded_evaluation_id'), 'scans', ['recorded_evaluation_id'], unique=False)
    op.create_foreign_key(op.f('fk_scans_recorded_evaluation_id_evaluations'), 'scans', 'evaluations', ['recorded_evaluation_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key(op.f('fk_scans_branch_id_branches'), 'scans', 'branches', ['branch_id'], ['id'], ondelete='SET NULL')
    op.create_check_constraint(
        op.f("ck_agent_keys_owner"), "agent_keys", "num_nonnulls(project_id, user_id) = 1"
    )
    op.drop_constraint(op.f("ck_scans_scan_source"), "scans", type_="check")
    op.create_check_constraint(op.f("ck_scans_scan_source"), "scans", _SOURCES)
    for statement in (_MAIN, _SCANS, _READ, _PARENTS, _HEADS, _FIGURES):
        op.execute(statement)


def downgrade() -> None:
    """Revert this revision.

    Merged and restored versions stay as scans that came without files, which the older release
    calls agent scans. Personal keys belong to no project, so they go.
    """
    op.execute("UPDATE scans SET source = 'agent' WHERE source IN ('merge', 'restore')")
    op.execute("DELETE FROM agent_keys WHERE project_id IS NULL")
    op.drop_constraint(op.f("ck_scans_scan_source"), "scans", type_="check")
    op.create_check_constraint(op.f("ck_scans_scan_source"), "scans", _OLD_SOURCES)
    op.drop_constraint(op.f("ck_agent_keys_owner"), "agent_keys", type_="check")
    op.drop_constraint(op.f('fk_scans_branch_id_branches'), 'scans', type_='foreignkey')
    op.drop_constraint(op.f('fk_scans_recorded_evaluation_id_evaluations'), 'scans', type_='foreignkey')
    op.drop_index(op.f('ix_scans_recorded_evaluation_id'), table_name='scans')
    op.drop_index('ix_scans_project_id_push_digest', table_name='scans')
    op.drop_index('ix_scans_project_id_created_at', table_name='scans')
    op.drop_index('ix_scans_project_id_content_id', table_name='scans')
    op.drop_index(op.f('ix_scans_branch_id'), table_name='scans')
    op.drop_column('scans', 'comparison')
    op.drop_column('scans', 'needs_users')
    op.drop_column('scans', 'holds_users')
    op.drop_column('scans', 'total_usd')
    op.drop_column('scans', 'recorded_evaluation_id')
    op.drop_column('scans', 'system')
    op.drop_column('scans', 'push_digest')
    op.drop_column('scans', 'content_id')
    op.drop_column('scans', 'message')
    op.drop_column('scans', 'branch_id')
    op.drop_column('evaluations', 'engine_id')
    op.drop_constraint(op.f('fk_definition_set_versions_branch_id_branches'), 'definition_set_versions', type_='foreignkey')
    op.drop_constraint(op.f('fk_definition_set_versions_created_by_agent_key_id_agent_keys'), 'definition_set_versions', type_='foreignkey')
    op.drop_index(op.f('ix_definition_set_versions_branch_id'), table_name='definition_set_versions')
    op.drop_column('definition_set_versions', 'shared')
    op.drop_column('definition_set_versions', 'branch_id')
    op.drop_column('definition_set_versions', 'message')
    op.drop_column('definition_set_versions', 'created_by_agent_key_id')
    op.drop_constraint(op.f('fk_agent_keys_user_id_users'), 'agent_keys', type_='foreignkey')
    op.drop_index(op.f('ix_agent_keys_user_id'), table_name='agent_keys')
    op.alter_column('agent_keys', 'project_id',
               existing_type=sa.UUID(),
               nullable=False)
    op.drop_column('agent_keys', 'user_id')
    op.drop_index(op.f('ix_scan_tags_scan_id'), table_name='scan_tags')
    op.drop_table('scan_tags')
    op.drop_index(op.f('ix_scan_parents_parent_id'), table_name='scan_parents')
    op.drop_table('scan_parents')
    op.drop_index(op.f('ix_scan_changes_to_scan_id'), table_name='scan_changes')
    op.drop_index(op.f('ix_scan_changes_project_id'), table_name='scan_changes')
    op.drop_index(op.f('ix_scan_changes_from_scan_id'), table_name='scan_changes')
    op.drop_table('scan_changes')
    op.drop_index(op.f('ix_history_events_scan_id'), table_name='history_events')
    op.drop_index(op.f('ix_history_events_evaluation_id'), table_name='history_events')
    op.drop_index('ix_history_events_project_id_at', table_name='history_events')
    op.drop_index(op.f('ix_history_events_definition_set_version_id'), table_name='history_events')
    op.drop_index(op.f('ix_history_events_branch_id'), table_name='history_events')
    op.drop_table('history_events')
    op.drop_table('deployment_settings')
    op.drop_index(op.f('ix_branches_merged_scan_id'), table_name='branches')
    op.drop_index(op.f('ix_branches_head_scan_id'), table_name='branches')
    op.drop_index(op.f('ix_branches_from_scan_id'), table_name='branches')
    op.drop_table('branches')
    op.drop_table('device_sign_ins')
