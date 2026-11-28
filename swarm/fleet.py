"""Runs personas in parallel. Each persona is one job: card, calendar, posts."""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import agents, db
from .llm import LLMError

log = logging.getLogger("swarm")
WORKERS = 5


class Fleet:
    def __init__(self, llm, workers: int = WORKERS):
        self.llm = llm
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="persona")
        self.stopping: set[int] = set()
        self._lock = threading.Lock()

    def start(self, persona_id: int, days: int) -> bool:
        """Queue a job. Returns False if this persona already has one."""
        with self._lock:
            if db.one("SELECT 1 AS x FROM runs WHERE persona_id=? AND state IN ('queued','running')",
                      persona_id):
                return False
            run_id = db.insert("runs", persona_id=persona_id)
            self.stopping.discard(persona_id)
        self.pool.submit(self._run, run_id, persona_id, days)
        return True

    def stop(self, persona_id: int) -> None:
        self.stopping.add(persona_id)

    def _run(self, run_id: int, persona_id: int, days: int) -> None:
        try:
            self._work(run_id, persona_id, days)
        except LLMError as e:
            db.update("runs", run_id, state="failed", stage="Stopped by an error", error=str(e))
            db.event(persona_id, "fleet", str(e))
        except Exception as e:
            if not db.one("SELECT id FROM personas WHERE id=?", persona_id):
                return  # Deleted while running.
            log.exception("run %s failed", run_id)
            db.update("runs", run_id, state="failed", stage="Stopped by an error",
                      error=f"Unexpected error: {e}")

    def _work(self, run_id: int, persona_id: int, days: int) -> None:
        def stage(text: str, **more):
            db.update("runs", run_id, stage=text, state="running", **more)

        def say(agent: str, message: str):
            db.event(persona_id, agent, message)

        def stopped() -> bool:
            if persona_id not in self.stopping:
                return False
            db.update("runs", run_id, state="stopped", stage="Stopped")
            return True

        if stopped():
            return
        persona = db.one("SELECT * FROM personas WHERE id=?", persona_id)
        card = persona["card"]
        if not card:
            stage("Inventing the persona")
            card, _ = agents.create_persona(self.llm, persona["niche"], persona["hint"],
                                            persona["audience_hint"], persona["name"])
            db.update("personas", persona_id, card=card, name=card["name"])
            say("persona", f"Created {card['name']}: {card['tagline']}")
        if days == 0:
            db.update("runs", run_id, state="done", stage="Persona ready")
            return
        if stopped():
            return
        if not db.one("SELECT id FROM posts WHERE persona_id=?", persona_id):
            stage("Planning 30 days")
            entries, _ = agents.plan_calendar(self.llm, card)
            start = (date.today() + timedelta(days=1)).isoformat()
            with db.transaction():
                for e in entries:
                    db.insert("posts", persona_id=persona_id, **e)
                db.update("personas", persona_id, start_date=start)
            say("planner", f"Planned {len(entries)} days")

        todo = db.all("SELECT * FROM posts WHERE persona_id=? AND status='planned' "
                      "ORDER BY day LIMIT ?", persona_id, days)
        stage("Writing", total=len(todo))
        for n, entry in enumerate(todo, 1):
            if stopped():
                return
            stage(f"Writing day {entry['day']}")
            history = db.all("SELECT day, hook, caption FROM posts WHERE persona_id=? "
                             "AND status!='planned' ORDER BY day", persona_id)
            post, _ = agents.produce_post(self.llm, card, entry, history, on_step=say)
            db.update("posts", entry["id"], source=self.llm.provider.name, **post)
            db.update("runs", run_id, done=n)
        db.update("runs", run_id, state="done", stage="Finished")
