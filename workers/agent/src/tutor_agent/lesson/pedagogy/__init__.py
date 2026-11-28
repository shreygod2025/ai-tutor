"""The Pedagogical Engine: how a learning target is taught, from policy and evidence.

The Lesson Engine owns the cursor (which target, which position); this package decides
the teaching move at that position; the model expresses it. Every policy is a pure
function of its arguments and ``LIMITS.lesson.pedagogy``: no I/O, no model call, no
reading of the learner's words (the assessor's structured reading and the credits it
quotes are the evidence). It teaches a Blueprint v3 target in chunks.

- ``assessment``: the assessor's card and the acceptance of its reading (assessment_card,
  assess_result, Credit).
- ``feedback``: the one response action and its praise flag (FeedbackPolicy).
- ``evidence``: per-question evidence for the session record (LearningEvidence).
- ``teaching``: the next move for a target, as a state machine on its chunks, and the
  credits a learner's words earn (TeachingPolicy, Move, Evidence, Clock, Prefs).
- ``checks``, ``remediation``, ``mastery``: what is asked and when, the hint ladder after
  a miss, and when a target counts as learned (ChecksPolicy, RemediationPolicy,
  MasteryPolicy).
- ``session``: which target next, retrieval and the short-session plan (SessionPolicy).
- ``state``: a target's state and its checkpoint form (TargetState, ChunkRecord,
  CheckRecord).
- ``target``: what the policies read of a Blueprint v3 learning target.
"""

from tutor_agent.lesson.pedagogy.assessment import (
    Assessment,
    Credit,
    assess_result,
    assessment_card,
)
from tutor_agent.lesson.pedagogy.checks import ChecksPolicy
from tutor_agent.lesson.pedagogy.config import DEFAULT, PolicyConfig
from tutor_agent.lesson.pedagogy.evidence import LearningEvidence, QuestionEvidence
from tutor_agent.lesson.pedagogy.feedback import FeedbackPolicy, TeachingDecision, choose_action
from tutor_agent.lesson.pedagogy.mastery import MasteryPolicy
from tutor_agent.lesson.pedagogy.remediation import Diagnosis, RemediationPolicy, Rung
from tutor_agent.lesson.pedagogy.session import Pick, SessionPlan, SessionPolicy
from tutor_agent.lesson.pedagogy.state import (
    CheckRecord,
    ChunkRecord,
    TargetState,
    TargetStates,
    fresh,
)
from tutor_agent.lesson.pedagogy.teaching import (
    Clock,
    Evidence,
    Move,
    OpenCriterion,
    Prefs,
    TeachingPolicy,
)
from tutor_agent.praise import compute_praise_allowed

__all__ = [
    "DEFAULT",
    "Assessment",
    "CheckRecord",
    "ChecksPolicy",
    "ChunkRecord",
    "Clock",
    "Credit",
    "Diagnosis",
    "Evidence",
    "FeedbackPolicy",
    "LearningEvidence",
    "MasteryPolicy",
    "Move",
    "OpenCriterion",
    "Pick",
    "PolicyConfig",
    "Prefs",
    "QuestionEvidence",
    "RemediationPolicy",
    "Rung",
    "SessionPlan",
    "SessionPolicy",
    "TargetState",
    "TargetStates",
    "TeachingDecision",
    "TeachingPolicy",
    "assess_result",
    "assessment_card",
    "choose_action",
    "compute_praise_allowed",
    "fresh",
]
