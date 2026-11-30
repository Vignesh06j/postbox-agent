"""One local worker drives durable inbox jobs through the main-agent graph."""

import os
import threading
from pathlib import Path
from uuid import uuid4

from langgraph.types import Command
from langchain_core.callbacks import BaseCallbackHandler
from langsmith.utils import tracing_is_enabled

from src.workflow import config, open_workflow, start_input
from src.calendar_ui import preferences


class AgentPaused(RuntimeError):
    pass


class KillGuard(BaseCallbackHandler):
    raise_error = True

    def __init__(self, worker):
        self.worker = worker

    def on_chain_start(self, serialized, inputs, **kwargs):
        if self.worker.paused:
            raise AgentPaused("Agent paused by kill switch")


class MailWorker:
    def __init__(self, queue, calendar, *, workflow_factory=open_workflow, trusted_domains=None, auto_actions=False, reply_profile=None):
        self.queue = queue
        self.calendar = str(Path(calendar).resolve())
        self.workflow_factory = workflow_factory
        self.trusted_domains = trusted_domains or []
        self.auto_actions = auto_actions
        self.reply_profile = reply_profile
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.thread = None
        self.lock_file = None
        self.pause_file = self.queue.root / "agent.paused"

    @property
    def paused(self):
        return self.pause_file.exists()

    def set_paused(self, paused):
        if paused:
            self.pause_file.write_text("Paused by local owner\n", encoding="utf-8")
        else:
            self.pause_file.unlink(missing_ok=True)
        self.wake.set()

    def start(self):
        self.lock_file = (self.queue.root / "worker.lock").open("a+b")
        self.lock_file.seek(0, 2)
        if self.lock_file.tell() == 0:
            self.lock_file.write(b"0")
            self.lock_file.flush()
        self.lock_file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock_file.close()
            self.lock_file = None
            raise RuntimeError("Another inbox worker already owns this workspace.")
        self.queue.recover()
        self.thread = threading.Thread(target=self.run, name="postbox-worker", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopped.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=3)
        # Do not release the single-worker lock while an active inference is running.
        if self.lock_file and (not self.thread or not self.thread.is_alive()):
            self.lock_file.close()
            self.lock_file = None

    def run(self):
        while not self.stopped.is_set():
            if not self.process_one():
                self.wake.wait(1)
                self.wake.clear()

    def process_one(self):
        if self.paused:
            return False
        job = self.queue.claim()
        if not job:
            return False
        try:
            row = self.queue.message(job["message_id"])
            self.queue.prepare_context(row)
            cfg = config("mail-" + row["id"])
            cfg["callbacks"] = [KillGuard(self)]
            with self.workflow_factory(self.queue.root / "workflow") as (graph, _):
                saved = graph.get_state(cfg)
                pending_review = any(task.interrupts for task in saved.tasks)
                inputs = None
                should_run = True
                if not saved.values:
                    settings = preferences(self.queue)
                    inputs = start_input(row["email_path"], self.calendar, cfg["configurable"]["thread_id"],
                                         trusted_domains=self.trusted_domains, auto_actions=self.auto_actions,
                                         owner_timezone=settings["timezone"],
                                         reply_profile=self.reply_profile() if self.reply_profile else None,
                                         scheduling_policy={k: settings[k] for k in ("afternoon_start", "afternoon_end")})
                elif pending_review:
                    if job["operation"] == "resume":
                        inputs = Command(resume={"decision": job["decision"]})
                    else:
                        should_run = False
                elif not saved.next:
                    should_run = False
                if should_run:
                    if tracing_is_enabled() is True:
                        cfg["run_id"] = uuid4()
                        self.queue.record_trace(row["id"], cfg["run_id"], job["operation"])
                    for namespace, updates in graph.stream(inputs, cfg, stream_mode="updates", subgraphs=True, durability="sync"):
                        names = [name for name in updates if name != "__interrupt__"]
                        if names:
                            self.queue.progress(row["id"], names[-1].replace("_", " ").capitalize())
                snapshot = graph.get_state(cfg)
                interrupts = [item.value for task in snapshot.tasks for item in task.interrupts]
                self.queue.finish(job, snapshot.values, interrupts)
        except AgentPaused:
            self.queue.requeue(job)
        except Exception as exc:
            self.queue.fail(job, f"{type(exc).__name__}: {str(exc)[:600]}")
        return True
