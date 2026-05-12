"""
OrchestratorAgent — coordinates all agents to execute multi-step plans.
Routes tasks to the right agent, handles dependencies between steps,
and aggregates results into a coherent response.
"""

import logging
import json
from typing import List, Dict, Any, Optional, Callable

from src.agents.planner_agent import PlannerAgent
from src.agents.decision_agent import DecisionAgent
from src.agents.memory_agent import MemoryAgent
from src.memory.session_memory import get_session

logger = logging.getLogger(__name__)


class OrchestratorAgent:
    """
    Central coordinator for multi-agent execution.

    Flow:
    1. Receive user request
    2. Check if complex (needs planning) or simple (direct tool call)
    3. For complex: PlannerAgent generates steps
    4. For each step: DecisionAgent checks risk
    5. Execute via tool_executor (MCP tools)
    6. MemoryAgent stores results
    7. Return aggregated response
    """

    def __init__(self, tool_executor: Callable, email_agent=None):
        """
        Args:
            tool_executor: Function that calls MCP tools (call_tool in ui_server)
            email_agent: EmailAgent instance for email-specific operations
        """
        self.execute_tool  = tool_executor
        self.planner       = PlannerAgent()
        self.decision      = DecisionAgent()
        self.memory        = MemoryAgent()
        self.email_agent   = email_agent
        self.session       = get_session()

    def run(self, user_request: str, session_context: str = "") -> Dict:
        """
        Execute a user request through the multi-agent pipeline.

        Returns:
            {response: str, steps_taken: list, suggestions: list, needs_confirm: bool}
        """
        # Check if this needs multi-step planning
        if not self.planner.is_complex(user_request):
            # Simple request — let the normal flow handle it
            return {"use_normal_flow": True}

        logger.info(f"Complex request detected, planning: {user_request[:60]}")

        # Generate plan
        plan = self.planner.plan(user_request, session_context)
        if not plan:
            return {"use_normal_flow": True}

        # Check if any step is high-risk
        high_risk_steps = []
        for step in plan:
            risk = self.decision.classify_action_risk(step["tool"], step.get("params",{}))
            if risk["risk"] == "high":
                high_risk_steps.append(step)

        if high_risk_steps:
            # Show plan and ask for confirmation
            plan_text = self.planner.explain_plan(plan)
            high_risk_text = "\n".join([
                f"⚠️ Step {s['step']}: {s['tool']} — {self.decision.classify_action_risk(s['tool'], s.get('params',{}))['reason']}"
                for s in high_risk_steps
            ])
            return {
                "response": f"{plan_text}\n\n{high_risk_text}\n\nType **confirm** to proceed or **cancel** to abort.",
                "needs_confirm": True,
                "pending_plan": plan,
                "steps_taken": [],
                "suggestions": [],
            }

        # Execute plan
        return self._execute_plan(plan, user_request)

    def _execute_plan(self, plan: List[Dict], original_request: str) -> Dict:
        """Execute a validated plan step by step."""
        results = {}
        steps_taken = []
        final_response_parts = []

        for step in plan:
            tool   = step["tool"]
            params = step.get("params", {})
            reason = step.get("reason", tool)
            depends_on = step.get("depends_on")

            # Resolve dependencies — fill in results from previous steps
            if depends_on and depends_on in results:
                params = self._resolve_params(params, results[depends_on])

            logger.info(f"Executing step {step['step']}: {tool}")

            # Handle special agent tools
            if tool == "classify_email_intent" and self.email_agent:
                email_id = params.get("email_id","")
                emails = self.session.emails
                email = next((e for e in emails if e.get("id") == email_id), None)
                if email:
                    classification = self.email_agent.classify_intent(email)
                    result = {"success": True, "classification": classification}
                else:
                    result = {"success": False, "error": "Email not found"}

            elif tool == "detect_unreplied_emails" and self.email_agent:
                hours = params.get("hours", 48)
                unreplied = self.email_agent.detect_unreplied(hours)
                result = {"success": True, "unreplied": unreplied, "count": len(unreplied)}

            elif tool == "generate_reply" and self.email_agent:
                email_id    = params.get("email_id","")
                instruction = params.get("instruction","")
                emails = self.session.emails
                email = next((e for e in emails if e.get("id") == email_id), None)
                if email:
                    draft = self.email_agent.generate_reply(email, instruction)
                    result = {"success": True, "draft": draft}
                else:
                    result = {"success": False, "error": "Email not found"}

            elif tool == "memory_search":
                query = params.get("query","")
                memories = self.memory.recall(query, top_k=5)
                result = {"success": True, "memories": memories}

            elif tool == "memory_store":
                text  = params.get("text","")
                mtype = params.get("type","general")
                self.memory.store.add(text, {"type": mtype})
                result = {"success": True, "message": "Stored in memory"}

            else:
                # Regular MCP tool
                result = self.execute_tool(tool, params)

            results[step["step"]] = result
            steps_taken.append({"step": step["step"], "tool": tool, "reason": reason, "success": result.get("success", True)})

            # Collect response parts
            if result.get("success", True):
                if "emails" in result:
                    final_response_parts.append(f"Found {result.get('count',0)} emails")
                elif "message" in result:
                    final_response_parts.append(result["message"])
                elif "draft" in result:
                    final_response_parts.append(f"Draft reply:\n{result['draft']}")
                elif "classification" in result:
                    c = result["classification"]
                    final_response_parts.append(f"Email intent: {c.get('intent','')} (urgency: {c.get('urgency','')})\nSuggested action: {c.get('suggested_action','')}")

        # Store this interaction in memory
        self.memory.remember_decision(
            f"Executed plan for: {original_request[:100]}",
            f"Steps: {[s['tool'] for s in steps_taken]}"
        )

        # Generate suggestions for next actions
        suggestions = self.decision.suggest_next_actions({
            "emails": self.session.emails,
            "events": self.session.events,
            "recent_action": original_request,
        })

        response = "\n\n".join(final_response_parts) if final_response_parts else "Plan executed successfully."

        return {
            "response": response,
            "steps_taken": steps_taken,
            "suggestions": suggestions,
            "needs_confirm": False,
        }

    def _resolve_params(self, params: Dict, previous_result: Dict) -> Dict:
        """Fill in placeholder params from previous step results."""
        resolved = {}
        for k, v in params.items():
            if isinstance(v, str) and "{{" in v:
                # Extract email IDs from previous result
                if "email_ids" in k or "email_id" in k:
                    emails = previous_result.get("emails", [])
                    if emails:
                        if "email_ids" in k:
                            resolved[k] = [e["id"] for e in emails[:10]]
                        else:
                            resolved[k] = emails[0]["id"]
                    else:
                        resolved[k] = v
                else:
                    resolved[k] = v
            else:
                resolved[k] = v
        return resolved
