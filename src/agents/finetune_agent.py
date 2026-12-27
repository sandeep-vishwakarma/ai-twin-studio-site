"""Agent — Fine-tune: retrains the writer on your approved scripts when enough new ones exist."""

from src import finetune
from src.agents.base import Agent, AgentResult


class FinetuneAgent(Agent):
    name = "finetune"

    def run(self) -> AgentResult:
        st = finetune.status(self.s)
        if not st["ready"]:
            return AgentResult(
                summary=f"collecting training data: {st['examples']}/{st['needed']} approved examples"
            )
        self.ctx.llm.unload()  # training needs the memory Ollama would use
        notes: list[str] = []
        entry = finetune.run(self.s, log=notes.append)
        verdict = "now writing with the tuned model ✅" if entry["promoted"] else "kept the current model"
        return AgentResult(
            summary=f"{entry['version']}: base {entry['base_score']:.2f} vs tuned {entry['tuned_score']:.2f} — {verdict}",
            produced=int(entry["promoted"]),
            notes=notes,
        )
