"""Questions about what a system does, and the load file the answers come to."""

from stackweight.define.copies import CopyPlan
from stackweight.define.model import AnswerError, Choice, Question, check_answer
from stackweight.define.parts import Parts, parts_of
from stackweight.define.plan import Plan, gaps
from stackweight.define.text import LoadTextError
from stackweight.define.writer import Written, write_load

__all__ = [
    "AnswerError",
    "Choice",
    "CopyPlan",
    "LoadTextError",
    "Parts",
    "Plan",
    "Question",
    "Written",
    "check_answer",
    "gaps",
    "parts_of",
    "write_load",
]
