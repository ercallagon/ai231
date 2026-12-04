"""The router's "agent" route on LangChain's create_agent (LangGraph underneath).

LangChain owns the loop: model calls, tool-call parsing and dispatch, message history, the step and tool-call
limits, and the one-correction jump back to the model. Swift supplies only its domain rules, as middleware around
that loop and as the tools' own state (agent_loop.Loop): verified pipelines as tools, the private-detail guard on
web queries, grounded figures, receipts in Swift's own words, plain spoken answers, and the user's interruption.

Tools run one at a time in the model's order (max_concurrency=1): the guards read state earlier tools wrote, and a
device or task must never run after the user interrupts or out of the order the model asked for.
"""

from time import perf_counter

from langchain.agents import create_agent
from langchain.agents.middleware import (AgentMiddleware, ModelCallLimitMiddleware, ToolCallLimitMiddleware,
                                         hook_config)
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
import json
from langsmith import tracing_context
import openai

from . import agent_loop, llm, research
from .agent_loop import MAX_ROUNDS, MAX_SECONDS, MAX_TOKENS, MAX_TOOL_CALLS, plain

BUDGET_SPENT = "The tool budget for this request is used up; answer with what is verified."
MODEL_FAILURES = (openai.APIError, RuntimeError, KeyError, IndexError, TypeError, ValueError)


class Interrupted(Exception):
    """The user interrupted the turn: nothing further may run."""


class Stalled(Exception):
    """Swift refused the same call the same way twice."""


class OutOfTime(Exception):
    """The turn's wall-clock or token budget is spent."""


class DefinitiveUnavailable(Exception):
    """A required spreadsheet value is missing and cannot be recovered by another model step."""


class SwiftGuards(AgentMiddleware):
    def __init__(self, state, question, started, spend):
        super().__init__()
        self.state, self.question, self.started, self.spend = state, question, started, spend
        self.corrected, self.verdict = False, None

    def before_model(self, agent_state, runtime):
        if self.state.stopped():
            raise Interrupted
        if perf_counter() - self.started > MAX_SECONDS or self.spend["tokens"] > MAX_TOKENS:
            raise OutOfTime
        if self.state.stalled:  # no further paid step for a call Swift has already refused the same way
            raise Stalled

    @hook_config(can_jump_to=["model"])
    def after_model(self, agent_state, runtime):
        message = agent_state["messages"][-1]
        if not isinstance(message, AIMessage) or message.tool_calls:  # tools to run (or limiter replies) first
            if isinstance(message, AIMessage) and not self.state.stopped():
                self.state.prefetch([str(call["args"]["query"]) for call in message.tool_calls[
                    :max(MAX_TOOL_CALLS - len(self.state.calls), 0)]
                    if call["name"] == "search_documents" and call["args"].get("query")])
            return None
        extra = self.state.unverified(plain(message.text), self.question)
        if extra and not self.corrected and self.spend["rounds"] < MAX_ROUNDS:  # one chance to verify or drop them
            self.corrected = True
            return {"jump_to": "model", "messages": [HumanMessage(
                f"No tool returned these figures: {', '.join(sorted(extra))}. Verify them with a tool (calculate "
                "for derived figures) or leave them out, then answer again.")]}
        self.verdict = "unverified_figures" if extra else None
        return None

    def wrap_tool_call(self, request, handler):
        """Interruption first, then Swift's budget, then the tool; failures go back to the model as data."""
        if self.state.stopped():  # nothing more runs once the user interrupts, least of all a device or task
            raise Interrupted
        call = request.tool_call
        if perf_counter() - self.started > MAX_SECONDS:
            return ToolMessage(json.dumps({"error": BUDGET_SPENT}), tool_call_id=call["id"], name=call["name"])
        try:
            result = handler(request)
        except (KeyError, TypeError, ValueError, SyntaxError, ArithmeticError) as error:
            output = {"error": f"{type(error).__name__}: {error}"[:200]}
        except (RuntimeError, OSError) as error:  # a provider failed: report it, keep going
            output = {"error": f"The {call['name']} tool failed ({type(error).__name__}); it was not verified."}
        else:
            self.state.calls.append({"name": call["name"], "ok": "error" not in json.loads(result.content)})
            if self.state.definitive_unavailable:
                raise DefinitiveUnavailable
            return result
        self.state.calls.append({"name": call["name"], "ok": False})
        return ToolMessage(json.dumps(output, ensure_ascii=False), tool_call_id=call["id"], name=call["name"])


def tools(state, question):
    def tool(name, description, parameters):
        schema = {"type": "object", "properties": parameters, "required": list(parameters),
                  "additionalProperties": False}
        return StructuredTool(name=name, description=description, args_schema=schema,
                              func=lambda **args: json.dumps(state.use(name, args, question), ensure_ascii=False))
    reads = [StructuredTool(name=spec["function"]["name"], description=spec["function"]["description"],
                            args_schema=spec["function"]["parameters"],
                            func=lambda __name=spec["function"]["name"], **args: json.dumps(
                                state.use(__name, args, question), ensure_ascii=False))
             for spec in (state.reads.schemas(question) if getattr(state, "reads", None) else [])
             + (state.services.schemas(question) if getattr(state, "services", None) else [])]
    return [tool(name, *spec) for name, spec in agent_loop.offered(state).items()] + reads


def run(state: agent_loop.Loop, question):
    """One agent turn: LangChain's loop with Swift's guards; the result has the same shape as Loop.run's."""
    started, usage, spend = perf_counter(), [], {"model_ms": 0.0, "tokens": 0, "rounds": 0}

    def record(model_usage, elapsed):
        usage.append(model_usage)
        spend["model_ms"] += elapsed
        spend["rounds"] += 1
        spend["tokens"] += int((model_usage or {}).get("total_tokens") or 0)

    guards = SwiftGuards(state, question, started, spend)
    graph = create_agent(llm.chat_model(state.request_tools, record), tools(state, question),
                         system_prompt=state.messages(question)[0]["content"],
                         middleware=[guards, ModelCallLimitMiddleware(run_limit=MAX_ROUNDS, exit_behavior="error"),
                                     ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS, exit_behavior="continue")])
    finish = lambda status, answer, reason: state.finish(status, answer, reason, started, usage, spend["model_ms"],
                                                         spend["rounds"])
    try:
        with tracing_context(enabled=False):  # documents and questions never go to LangSmith, whatever the env says
            final = graph.invoke({"messages": state.messages(question)[1:]},
                                 {"max_concurrency": 1, "recursion_limit": 8 * MAX_ROUNDS + 4 * MAX_TOOL_CALLS})
    except Interrupted:
        return state.interrupted(started, usage, spend["model_ms"], spend["rounds"])
    except Stalled:
        return finish("abstained", "I stopped: Swift refused the same step twice.", "repeated_refusal")
    except DefinitiveUnavailable:
        result = state.definitive_unavailable
        return finish("abstained", result["answer"], result["reason"])
    except (OutOfTime, ModelCallLimitExceededError):
        return finish("abstained", "I couldn't finish that within my step limit, so I won't guess.", "step_limit")
    except MODEL_FAILURES:
        return finish("abstained", "I couldn't finish that because the language model was unavailable.",
                      "model_unavailable")
    if guards.verdict:
        return finish("abstained", "I found sources, but I couldn't verify every figure in my answer, so I won't "
                      "guess.", guards.verdict)
    if not (answer := plain(final["messages"][-1].text)):
        return finish("abstained", "I couldn't put together a verified answer.", "empty_answer")
    if research.requires_authority(question) and not state.verified_authority:
        failure = research.authority_abstention(state.authority_domains or ())
        return finish("abstained", failure["answer"], failure["reason"])
    return finish("answered", answer, None)
