from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Success[T]:
    value: T
    kind: Literal["success"] = "success"


@dataclass(frozen=True, slots=True)
class Failure[E]:
    error: E
    kind: Literal["failure"] = "failure"


type Result[T, E] = Success[T] | Failure[E]
