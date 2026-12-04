"""Planning records contain no salary, performance rating or protected HR fields."""
from datetime import date
from typing import Annotated, Literal
from pydantic import AwareDatetime, Field, model_validator
from app.api.schemas import Contract

ID = Annotated[str, Field(min_length=1, max_length=128)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
Method = Literal['Scrum', 'Kanban', 'Waterfall', 'Spiral', 'Prototyping', 'Hybrid']
DEFAULT_STAGES = ['enquiry', 'qualification', 'proposal', 'negotiation', 'won']
Stage = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')]


class EvidenceQuery(Contract):
    query: Annotated[str, Field(min_length=1, max_length=200)]
    source: Literal['operational', 'simulated', 'copied-unverified'] = 'simulated'
    project_id: ID | None = None
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 25


class Account(Contract):
    name: Text
    owner: ID
    classification: Literal['lead', 'client', 'former_client'] = 'lead'
    renewal: date | None = None


class Contact(Contract):
    account_id: ID
    name: Text
    role: str = Field(default='', max_length=200)
    address: str = Field(default='', max_length=320)


class Team(Contract):
    name: Text
    lead: ID
    method: Method = 'Kanban'
    method_reason: Text
    wip_limit: int = Field(default=5, ge=1, le=100)


class Member(Contract):
    team_id: ID
    principal: ID
    employee_id: ID | None = None
    skills: list[ID] = Field(default_factory=list, max_length=50)
    role: str = Field(default='', max_length=200)
    start: date
    end: date
    hours_per_week: float = Field(ge=0, le=80)
    working_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], min_length=1, max_length=7)

    @model_validator(mode='after')
    def valid_dates(self):
        if self.start > self.end or len(set(self.working_days)) != len(self.working_days) or any(d not in range(7) for d in self.working_days):
            raise ValueError('Invalid availability window or working days')
        return self


class Brief(Contract):
    clarity: Literal['stable', 'evolving'] | None = None
    change_frequency: Literal['low', 'high'] | None = None
    technical_risk: Literal['low', 'high'] | None = None
    compliance: bool | None = None
    size: Literal['small', 'large'] | None = None
    deadline: Literal['flexible', 'fixed'] | None = None
    dependencies: Literal['independent', 'staged'] | None = None
    experience: Literal['new', 'experienced'] | None = None
    client_availability: Literal['frequent', 'limited'] | None = None
    support_queue: bool = False


class Project(Contract):
    name: Text
    account_id: ID
    team_id: ID
    lead: ID
    baseline_scope: Text
    baseline_due: date
    budget_minor: int | None = Field(default=None, ge=0)
    currency: str = Field(default='INR', pattern=r'^[A-Z]{3}$')
    required_skills: list[ID] = Field(default_factory=list, max_length=50)
    brief: Brief = Field(default_factory=Brief)
    chosen_method: Method | None = None
    method_reason: str = Field(default='', max_length=4000)
    status: Literal['planned', 'active', 'completed', 'cancelled'] = 'planned'


class Milestone(Contract):
    project_id: ID
    name: Text
    due: date
    status: Literal['planned', 'accepted'] = 'planned'


class Task(Contract):
    project_id: ID
    milestone_id: ID | None = None
    title: Text
    owner: ID
    status: Literal['backlog', 'in_progress', 'blocked', 'done'] = 'backlog'
    priority: Literal['low', 'normal', 'high', 'critical'] = 'normal'
    estimate_hours: float = Field(ge=0, le=10000)
    due: date
    dependencies: list[ID] = Field(default_factory=list, max_length=100)


class Allocation(Contract):
    project_id: ID
    member_id: ID
    start: date
    end: date
    hours_per_week: float = Field(gt=0, le=80)

    @model_validator(mode='after')
    def valid_dates(self):
        if self.start > self.end:
            raise ValueError('End precedes start')
        return self


class Communication(Contract):
    account_id: ID
    project_id: ID | None = None
    channel: Literal['meeting', 'email', 'phone', 'note']
    occurred_at: AwareDatetime
    participants: list[ID] = Field(min_length=1, max_length=100)
    notes: Text
    owner: ID
    follow_up: date | None = None
    status: Literal['open', 'closed'] = 'open'


class Decision(Contract):
    project_id: ID
    communication_id: ID | None = None
    statement: Text
    owner: ID
    due: date | None = None
    status: Literal['candidate', 'approved', 'fulfilled', 'withdrawn'] = 'candidate'


class Change(Contract):
    project_id: ID
    description: Text
    due: date | None = None
    cost_minor: int | None = Field(default=None, ge=0)
    status: Literal['proposed', 'approved', 'rejected'] = 'proposed'


class Deliverable(Contract):
    project_id: ID
    name: Text
    evidence: Text
    status: Literal['draft', 'submitted', 'accepted', 'rejected'] = 'draft'


class Issue(Contract):
    account_id: ID
    project_id: ID | None = None
    title: Text
    kind: Literal['risk', 'issue', 'escalation'] = 'issue'
    severity: Literal['low', 'medium', 'high', 'critical']
    owner: ID
    due: date
    status: Literal['open', 'resolved'] = 'open'
    resolution: str = Field(default='', max_length=4000)


class Pipeline(Contract):
    name: Text
    stages: list[Stage] = Field(default_factory=lambda: DEFAULT_STAGES.copy(), min_length=2, max_length=12)

    @model_validator(mode='after')
    def valid_stages(self):
        if self.stages[0] != 'enquiry' or self.stages[-1] != 'won' or 'lost' in self.stages or len(set(self.stages)) != len(self.stages):
            raise ValueError('Use unique stages from enquiry through won; lost is available separately')
        return self


class Opportunity(Contract):
    account_id: ID
    pipeline_id: ID | None = None
    title: Text
    owner: ID
    source: Text
    stage: Stage = 'enquiry'
    expected_minor: int = Field(ge=0)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    next_action: Text
    follow_up: date
    closure_reason: str = Field(default='', max_length=4000)


class Proposal(Contract):
    opportunity_id: ID
    scope: Text
    price_minor: int = Field(ge=0)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    deadline: date
    status: Literal['draft', 'review', 'approved', 'rejected'] = 'draft'


class Requirement(Contract):
    project_id: ID
    communication_id: ID | None = None
    description: Text
    acceptance_criteria: Text
    status: Literal['candidate', 'reviewed', 'approved', 'rejected'] = 'candidate'


class Artifact(Contract):
    project_id: ID
    kind: Literal['sprint_goal', 'backlog_review', 'stage_approval', 'risk_review', 'prototype_feedback', 'hybrid_definition']
    title: Text
    notes: Text
    owner: ID
    due: date
    status: Literal['planned', 'reviewed'] = 'planned'


class Agreement(Contract):
    account_id: ID
    proposal_id: ID
    title: Text
    evidence_reference: Text
    renewal: date | None = None
    status: Literal['draft', 'externally_executed', 'expired'] = 'draft'


SCHEMAS = {'account': Account, 'contact': Contact, 'team': Team, 'member': Member,
           'project': Project, 'milestone': Milestone, 'task': Task, 'allocation': Allocation,
           'communication': Communication, 'decision': Decision, 'change': Change,
           'deliverable': Deliverable, 'issue': Issue, 'opportunity': Opportunity, 'proposal': Proposal,
           'requirement': Requirement, 'artifact': Artifact, 'agreement': Agreement, 'pipeline': Pipeline}


class Mutation(Contract):
    operation_id: ID
    expected_version: int = Field(ge=0)
    store_id: ID
    source: Literal['operational', 'simulated', 'copied-unverified']
    reason: Text
    data: dict = Field(max_length=30)


class Scenario(Contract):
    opportunity_id: ID
    team_id: ID
    start: date
    end: date
    required_hours: float = Field(gt=0, le=100000)
    required_skills: list[ID] = Field(default_factory=list, max_length=50)
    additional_staff_hours: float = Field(default=0, ge=0, le=100000)
    price_minor: int = Field(ge=0)
    hourly_cost_minor: int | None = Field(default=None, ge=0)
    other_cost_minor: int = Field(default=0, ge=0)

    @model_validator(mode='after')
    def valid_window(self):
        if not 0 <= (self.end - self.start).days <= 365:
            raise ValueError('Choose an ordered window of at most 366 days')
        return self
