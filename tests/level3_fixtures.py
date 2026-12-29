"""Synthetic agreement content with a hand-checked expected result. Not a real agreement."""
import asyncio

from app.config import Level3Settings
from app.services.domain_extractor import DomainExtractor


def text_page(number, *lines):
    return {"page_number": number, "content": [{"text": line} for line in lines]}


def table(rows, **extra):
    return {"table": {"headers": [], "rows": rows, **extra}}


WAGE_ROWS = [["Classification", "January 1, 2024", "January 1, 2025", "January 1, 2026"],
             ["Clerk", "$25.00", "$25.75", "$26.50"],
             ["Water Operator", "$31.10", "$32.03", "$32.99"]]


def record(category, data, *source_ids, clause=None):
    return {"category": category, "data": data, "source_ids": list(source_ids), "source_clause": clause}


class FakeModel:
    """Async stand-in for OpenAIClient. `respond(user)` returns records or raises."""

    def __init__(self, respond=lambda user: [], delay=0.0):
        self.respond, self.delay = respond, delay
        self.prompts, self.schemas = [], []
        self.active = self.peak = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def complete(self, system, user, schema):
        self.prompts.append(user)
        self.schemas.append(schema)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(self.delay)
            return {"records": self.respond(user), "warnings": []}, {"prompt_tokens": 100, "completion_tokens": 50}
        finally:
            self.active -= 1


def run(pages, respond=lambda user: [], quality="passed", checkpoint_dir=None, **settings):
    model = FakeModel(respond)
    extractor = DomainExtractor(Level3Settings(**settings), model, checkpoint_dir)
    return extractor.extract({"pages": pages}, "agreement.pdf", quality), model
