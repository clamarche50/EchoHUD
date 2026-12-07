"""A replayable approval boundary for one reviewed batch in its owning task."""

from typing import TypedDict, cast

from filelock import FileLock
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from echo_backend.tools.move_ledger import MoveLedger


class MoveState(TypedDict, total=False):
    batch: str
    digest: str
    count: int


def advance(ledger: MoveLedger, batch: str, digest: str, *, approve: bool) -> int:
    def review(state: MoveState) -> MoveState:
        response = interrupt({"batch": state["batch"], "digest": state["digest"]})
        if response != state["digest"]:
            raise ValueError("The approval does not match the reviewed files.")
        ledger.approve(state["batch"], state["digest"])
        return {"digest": state["digest"]}

    def apply(state: MoveState) -> MoveState:
        return {"count": ledger.transfer(state["batch"], False)}

    directory = ledger.path.parent
    with (
        tracing_context(enabled=False, parent=False),
        FileLock(directory / "file-workflow.lock", timeout=15),
        SqliteSaver.from_conn_string(str(directory / "file-workflow.db")) as saver,
    ):
        graph = StateGraph(MoveState)
        graph.add_node("review", review)
        graph.add_node("apply", apply)
        graph.add_edge(START, "review")
        graph.add_edge("review", "apply")
        graph.add_edge("apply", END)
        app = graph.compile(checkpointer=saver)
        from langchain_core.runnables import RunnableConfig

        config: RunnableConfig = {"configurable": {"thread_id": batch}}
        checkpoint = app.get_state(config)
        if not checkpoint.values:
            if approve:
                raise ValueError("No matching reviewed proposal.")
            app.invoke({"batch": batch, "digest": digest}, config)
            return 0
        if checkpoint.values.get("digest") != digest:
            raise ValueError("Request a fresh preview.")
        if not approve or not checkpoint.next:
            return int(checkpoint.values.get("count", 0))
        if checkpoint.interrupts:
            result = app.invoke(Command(resume=digest), config)
        else:
            result = app.invoke(None, config)
        return int(cast(dict[str, int], result).get("count", 0))
