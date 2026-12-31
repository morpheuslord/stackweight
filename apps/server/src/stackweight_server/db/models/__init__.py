"""All table models. Importing this package registers every table on ``Base.metadata``."""

from stackweight_server.db.models.ai import AiSettingsRecord
from stackweight_server.db.models.alerts import Alert, AlertChannel, AlertDelivery, AlertRule
from stackweight_server.db.models.audit import AuditEvent
from stackweight_server.db.models.cloud_identity import CloudIdentityKey, CloudSignIn
from stackweight_server.db.models.history import (
    Branch,
    ChangeRecord,
    DeploymentSettings,
    DeviceSignIn,
    HistoryEvent,
    ScanParent,
    ScanTag,
)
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
from stackweight_server.db.models.security import CloudReading, CloudScan

__all__ = [
    "AgentKey",
    "AiSettingsRecord",
    "Alert",
    "AlertChannel",
    "AlertDelivery",
    "AlertRule",
    "AuditEvent",
    "BenchmarkEntry",
    "Branch",
    "ChangeRecord",
    "CloudIdentityKey",
    "CloudReading",
    "CloudScan",
    "CloudSignIn",
    "DefinitionSet",
    "DefinitionSetVersion",
    "DeploymentSettings",
    "DeviceSignIn",
    "EvaluationRecord",
    "HistoryEvent",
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
    "ScanParent",
    "ScanTag",
    "ScenarioRecord",
    "Team",
    "TeamMember",
    "User",
]
