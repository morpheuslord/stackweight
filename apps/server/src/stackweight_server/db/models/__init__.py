"""All table models. Importing this package registers every table on ``Base.metadata``."""

from stackweight_server.db.models.ai import AiSettingsRecord
from stackweight_server.db.models.audit import AuditEvent
from stackweight_server.db.models.identity import (
    Identity,
    PasswordResetToken,
    RecoveryCode,
    User,
)
from stackweight_server.db.models.load import BenchmarkEntry, DefinitionSet, DefinitionSetVersion
from stackweight_server.db.models.org import Invite, Organisation, OrgMember, Team, TeamMember
from stackweight_server.db.models.pricing import Price, PriceSnapshot
from stackweight_server.db.models.project import AgentKey, Project, ProjectGrant
from stackweight_server.db.models.scan import (
    EvaluationRecord,
    ParsedStackRecord,
    Scan,
    ScenarioRecord,
)

__all__ = [
    "AgentKey",
    "AiSettingsRecord",
    "AuditEvent",
    "BenchmarkEntry",
    "DefinitionSet",
    "DefinitionSetVersion",
    "EvaluationRecord",
    "Identity",
    "Invite",
    "OrgMember",
    "Organisation",
    "ParsedStackRecord",
    "PasswordResetToken",
    "Price",
    "PriceSnapshot",
    "Project",
    "ProjectGrant",
    "RecoveryCode",
    "Scan",
    "ScenarioRecord",
    "Team",
    "TeamMember",
    "User",
]
