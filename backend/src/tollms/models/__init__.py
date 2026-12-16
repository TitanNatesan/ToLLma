"""ORM entities. Importing this package registers every table on Base.metadata."""

from tollms.models.api_key import (  # noqa: F401
    ApiKey,
    ApiKeyIpRule,
    ApiKeyModelPermission,
    ApiKeyPolicy,
    ApiRequestLog,
    IpRuleType,
)
from tollms.models.attachment import Attachment  # noqa: F401
from tollms.models.benchmark import BenchmarkRun  # noqa: F401
from tollms.models.conversation import Conversation  # noqa: F401
from tollms.models.message import Message, Role  # noqa: F401
from tollms.models.message_history import GenerationRun, MessageVersion  # noqa: F401
from tollms.models.canonical_model import CanonicalModel  # noqa: F401
from tollms.models.model_repository import RepositoryModel, RepositorySource, SyncRun  # noqa: F401
from tollms.models.organization import (  # noqa: F401
    AuditLog,
    Invitation,
    InvitationKind,
    InvitationStatus,
    Membership,
    MembershipPermissionSet,
    MembershipState,
    Notification,
    Organization,
    OrgStatus,
    PermissionSet,
    PermissionSetPermission,
    Team,
    TeamMembership,
    TeamPermissionSet,
)
from tollms.models.accounting import UsageLedger  # noqa: F401
from tollms.models.budgets import BudgetEvent, BudgetHold, BudgetPool  # noqa: F401
from tollms.models.password_reset import PasswordResetToken  # noqa: F401
from tollms.models.provider import Provider, ProviderType  # noqa: F401
from tollms.models.provider_catalog import ProviderCatalog  # noqa: F401
from tollms.models.purge_audit import PurgeAuditLog  # noqa: F401
from tollms.models.registered_model import AIModel, EndpointType  # noqa: F401
from tollms.models.routing import KeyRoutingConfig, RoutingDecision  # noqa: F401
from tollms.models.guardrail import (  # noqa: F401
    Action,
    Category,
    DeliveryMode,
    Enforcement,
    EvaluatorType,
    GuardrailAssignment,
    GuardrailEvaluatorConfig,
    GuardrailPolicy,
    GuardrailRule,
    GuardrailTrigger,
    Severity,
    Source,
    Stage,
)
from tollms.models.prompt_logging import (  # noqa: F401
    PromptLog,
    PromptLoggingKeyOverride,
    PromptLoggingKeyTarget,
    PromptLoggingSetting,
)
from tollms.models.scores import Score  # noqa: F401
from tollms.models.request_log import ExportEvent, RequestLog, RequestStatus  # noqa: F401
from tollms.models.search_index import ConversationSearchEntry  # noqa: F401
from tollms.models.share import ConversationShare  # noqa: F401
from tollms.models.usage_aggregate import UsageDailyAggregate  # noqa: F401
from tollms.models.user import AuthProvider, PlatformRole, User  # noqa: F401
from tollms.models.privacy import (  # noqa: F401
    ConsentCategory,
    ConsentRecord,
    ConsentStatus,
    DSREvent,
    DSRRequest,
    DSRStatus,
    DSRType,
    RetentionPolicy,
)
from tollms.models.security_audit import SecurityAuditEvent  # noqa: F401
from tollms.models.governance import AbuseReport, ProviderPolicy  # noqa: F401
from tollms.models.incidents import (  # noqa: F401
    Complaint,
    Incident,
    LegalRequest,
    Subprocessor,
    VulnerabilityReport,
)
from tollms.models.legal import LegalAcceptance, LegalDocument  # noqa: F401
from tollms.models.prompts import (  # noqa: F401
    PromptAssociation,
    PromptTemplate,
    PromptVersion,
)
from tollms.models.embedding_models import EmbeddingModel  # noqa: F401
from tollms.models.kb import (  # noqa: F401
    KbChunk,
    KbDocument,
    KbIngestJob,
    KnowledgeBase,
)
from tollms.models.agents import (  # noqa: F401
    Agent,
    AgentApproval,
    AgentGrant,
    AgentGuardrailBinding,
    AgentKbBinding,
    AgentRun,
    AgentStep,
    AgentToolBinding,
    AgentVersion,
)
from tollms.models.embedding_mappings import (  # noqa: F401
    KbChunkEmbedding,
    KbEmbeddingMigration,
    MemoryFactEmbedding,
)
from tollms.models.memory import MemoryFact  # noqa: F401
from tollms.models.tracing import Span, Trace  # noqa: F401
from tollms.models.evals import EvalDataset, EvalItem, EvalRun  # noqa: F401
from tollms.models.secrets import (  # noqa: F401
    Secret,
    SecretAccessEvent,
    SecretVersion,
)
from tollms.models.tools import (  # noqa: F401
    McpServer,
    Tool,
    ToolCredential,
    ToolInvocation,
)
from tollms.models.outbox import OutboxEvent  # noqa: F401
