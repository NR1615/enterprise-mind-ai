"""Load the golden set and reject mistakes in it.

A wrong label is worse than no label: it makes a good search look bad, and
nobody notices. So the loader is strict, and a test runs it on every commit.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

GOLDEN_SET = Path(__file__).parent / "golden_set.jsonl"
TYPES = {"fact", "explain", "unanswerable"}
TEST_SHARE = 3  # out of 10: about 30% of questions are held out as the test split


@dataclass(frozen=True)
class Expected:
    document: str  # the original file name, e.g. "deepseek-r1.pdf"
    pages: tuple[int, ...]


@dataclass(frozen=True)
class Case:
    id: str
    type: str
    question: str
    expected: tuple[Expected, ...]  # empty: the documents don't contain the answer
    answer: str  # the reference answer, used later to grade generated answers

    @property
    def split(self) -> str:
        """ "dev" for tuning, "test" for the final report. Fixed by a hash of the id.

        Tuning settings while looking at the same questions you report on is
        overfitting to your own exam. A hash keeps the split stable as
        questions are added, and nobody can move a question to flatter a result.
        """
        bucket = int(hashlib.sha256(self.id.encode()).hexdigest(), 16) % 10
        return "test" if bucket < TEST_SHARE else "dev"

    @property
    def answerable(self) -> bool:
        return bool(self.expected)

    def is_relevant(self, document: str, page: int) -> bool:
        return any(e.document == document and page in e.pages for e in self.expected)


def parse_case(raw: dict, where: str) -> Case:
    for field in ("id", "type", "question", "expected", "answer"):
        if field not in raw:
            raise ValueError(f"{where}: missing '{field}'")
    if raw["type"] not in TYPES:
        raise ValueError(f"{where}: type must be one of {sorted(TYPES)}")
    if not raw["question"].strip():
        raise ValueError(f"{where}: empty question")

    expected = tuple(
        Expected(document=e["document"], pages=tuple(e["pages"])) for e in raw["expected"]
    )
    if raw["type"] == "unanswerable":
        if expected or raw["answer"]:
            raise ValueError(f"{where}: an unanswerable case has no pages and no answer")
    else:
        if not expected or not raw["answer"].strip():
            raise ValueError(f"{where}: needs expected pages and a reference answer")
        for e in expected:
            if not e.pages or any(not isinstance(p, int) or p < 1 for p in e.pages):
                raise ValueError(f"{where}: pages must be positive page numbers")

    return Case(raw["id"], raw["type"], raw["question"], expected, raw["answer"])


def dataset_hash(path: Path = GOLDEN_SET) -> str:
    """Recorded with every result, so a score always says which questions produced it."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def load_cases(path: Path = GOLDEN_SET) -> list[Case]:
    cases: list[Case] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        case = parse_case(json.loads(line), f"{path.name}:{number}")
        if case.id in seen:
            raise ValueError(f"{path.name}:{number}: duplicate id '{case.id}'")
        seen.add(case.id)
        cases.append(case)
    return cases
