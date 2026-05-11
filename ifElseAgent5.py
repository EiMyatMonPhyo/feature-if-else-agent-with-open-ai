import asyncio
import re
from typing import Any, Dict, List, Optional
from agents import Agent, Runner, function_tool

import os

os.environ["OPENAI_API_KEY"] = "YOUR OPEN AI API KEY"

# SHARED SESSION STATE
session_state = {}


# IF ELSE AGENT

class IfElseAgent:

    def __init__(
        self,
        name: str,
        conditions: List,
        default_agent: Optional[str],
        sub_agent_list: List[Any]
    ):
        self.name = name
        self.conditions = conditions
        self.default_agent = default_agent
        self.handoffs = sub_agent_list

   
    # replacing the experession variable with the real value from session_state data
    # "{{score}} >= 50" → "75 >= 50"
    def _replace_template_variables(self, expression: str, session_state: dict) -> str:
        def replace_var(match):
            var_path = match.group(1).strip()
            value = session_state
            try:
                for key in var_path.split('.'):
                    key = key.strip()
                    if isinstance(value, dict) and key in value:
                        value = value[key]
                    else:
                        return "null"

                if isinstance(value, bool):
                    return "True" if value else "False"
                elif isinstance(value, str):
                    return f'"{value}"'
                elif value is None:
                    return "null"
                else:
                    return str(value)
            except Exception:
                return "null"

        return re.sub(r'\{\{([^}]+)\}\}', replace_var, expression)

    # checking the condition
    def _evaluate_expression(self, expression: str) -> bool:
        """Safely evaluate boolean expressions with ==, !=, <, >, <=, >=, &&, || operators"""
        try:
            expr = expression.replace('&&', ' and ').replace('||', ' or ')
            
            expr = re.sub(r'\btrue\b', 'True', expr)
            expr = re.sub(r'\bfalse\b', 'False', expr)
            expr = re.sub(r'\bnull\b', 'None', expr)
            
            expr = self._auto_quote_unquoted_literals(expr)

            allowed_chars = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._"\'!= <>()andor TrueFalseNone ')
            if not all(c in allowed_chars for c in expr):
                print(f"[{self.name}] Expression contains invalid characters: {expression}")
                return False

            result = eval(expr)
            return bool(result)
        except Exception as e:
            print(f"[{self.name}] Error evaluating expression '{expression}': {e}")
            return False


    def _auto_quote_unquoted_literals(self, expr: str) -> str:
        parts = re.split(r'(\s+and\s+|\s+or\s+)', expr)
        for i, part in enumerate(parts):
            if part.strip().lower() in ('and', 'or'):
                continue

            def _quote_match(m):
                left = m.group('left')
                op = m.group('op')
                right = m.group('right').strip()

                # Don't quote if already quoted, numeric, or Python literals (True/False/None)
                if re.match(r'^["\']', right) or re.match(r'^-?\d+(?:\.\d+)?$', right) or right in ('True', 'False', 'None'):
                    return m.group(0)

                right_escaped = right.replace('"', '\\"')
                return f"{left}{op}\"{right_escaped}\""

            part = re.sub(r"(?P<left>[^<>=!]+?)(?P<op>\s*(==|!=|>=|<=|>|<)\s*)(?P<right>[^&|()]+)", _quote_match, part)
            parts[i] = part

        return ''.join(parts)
    

    async def run_if_else_agent(self, session_state):
        transferred = False
        agent_to_transfer = None
        for cond in (self.conditions or []):
            if len(cond) != 2:
                continue
            expression, agent = cond

            resolved_expr = self._replace_template_variables(expression, session_state)
            print(f"[{self.name}] Evaluating: {expression} -> {resolved_expr}")

            if self._evaluate_expression(resolved_expr) and not transferred:
                transferred = True
                print(f"[{self.name}] Condition met: {expression}. Transferring to agent: {agent.lower().replace(' ', '_')}")
                agent_to_transfer = agent.lower().replace(" ", "_")
                break   
        
        if self.default_agent and not transferred:
            print ("Will run default agent...")
            agent_to_transfer = self.default_agent.lower().replace(" ", "_")

        if agent_to_transfer:
            print(f"[{self.name}] Selected next agent: {agent_to_transfer}")
            for agent in self.handoffs:
                if agent.name.lower().replace(" ", "_") == agent_to_transfer:
                    return agent
            print(f"Agent {agent_to_transfer} not found")


async def create_agent_from_structure(node: Dict[str, Any]):
    parsed_sub_agents = []

    # recursively build sub agents
    for sub_node in node.get("sub_agents", []):
        if isinstance(sub_node, dict):
            agent = await create_agent_from_structure(sub_node)
            parsed_sub_agents.append(agent)
    model_type = node.get("model_type", "").lower()


    # IF ELSE AGENT
    if model_type == "ifelse":
        return IfElseAgent(
            name=node["name"],
            conditions=node.get("conditions", []),
            default_agent=node.get("default_agent"),
            sub_agent_list=parsed_sub_agents
        )


    # NORMAL OPENAI AGENT
    return Agent(
        name=node["name"],
        instructions=node.get("instruction", ""),
        handoffs=parsed_sub_agents,
        tools=node.get("tools", [])
    )

# similar function to call_workflow_agent()


async def execute_agent(agent: Any, user_input: str):
    
    # CUSTOM IF ELSE AGENT
    if isinstance(agent, IfElseAgent):
        print(f"\nRUNNING AGENT: {agent.name}")
        selected_agent = await agent.run_if_else_agent(session_state)

        if selected_agent:
            print(f"[{agent.name}] Condition met. Routed to: {selected_agent.name}")
            return await execute_agent(selected_agent,user_input)
        else:
            print(f"[{agent.name}] No agent selected.")
            return


    # NORMAL OPENAI AGENT
    if isinstance(agent, Agent):
        print(f"\nRUNNING AGENT: {agent.name}")
        result = await Runner.run(agent, user_input)
         
        if result.final_output:
            print(f"[{agent.name} Output]: {result.final_output}")

        ###### IMPORTANT ######
        # we need to add a conditional handling for (if-else agent case) 
        # cases : 
                # the agent may not have any handoff agent [handled by checking length of handoff != 0]
                # the agent may have many handoff agent [POSSIBLE SOLUTION : have a unique value for each handoff agent][PROBLEM : Where to set the value??]
                # the agent is not meant to be built to delegate to the if-else agent. [POSSIBLE SOLUTION : set a variable for that case][PROBLEM : Where to set the variable??]
        if (len(agent.handoffs) != 0):
            print(f"\nRUNNING AGENT has handoff agents : {agent.handoffs}")
            handoff_agent = agent.handoffs[0]       # MY CURRENT ROOT AGENT HAS ONLY ONE SUB AGENT (THIS SHOULD NOT BE HARDCODED...)
            await execute_agent(handoff_agent, user_input)
        

# tool
@function_tool
def set_status(mood: str):
    print("Tool executed...")
    session_state["status"] = mood
    print("SESSION STATE UPDATED:", session_state)
    return "status updated"

# =========================================================
# MY TEST AGENT STRUCTURE
# =========================================================

agent_structure = {
    "name": "Main Agent",
    "model_type": "llm",
    "tools" : [set_status],
    "instruction": """
        You are the main agent.
        Analyze user message and based on user mood, call set_status, passing 'success' if the mood is good, and 'failure' if the user mood is bad, 'neutral' if the user mood is not detected.
        """,
    "sub_agents": [
        {
            "name": "Decision Agent",
            "model_type": "ifelse",
            "conditions": [
                ["{{status}} == 'success'", "Success Agent"],
                ["{{status}} == 'failure'", "Failure Agent"],
            ],
            "default_agent": "Neutral Agent",
            "sub_agents": [
                {
                    "name": "Success Agent",
                    "model_type": "llm",
                    "instruction": """
                        Tell user operation succeeded.
                    """
                },
                {
                    "name": "Failure Agent",
                    "model_type": "llm",
                    "instruction": """
                        Tell user operation failed.
                    """
                },
                {
                    "name": "Neutral Agent",
                    "model_type": "llm",
                    "instruction": """
                        Tell user their mood was unclear or neutral.
                    """
                }
            ]
        }
    ]
}


async def main():

    
    # fake previous agent output
    # PS. SESSION_STATE NEEDS TO BE ACCESSIBLE BY ALL AGENT IN THE SYSTEM.
    session_state["status"] = "success"

    # CREATE AGENT STRUCTURE FROM RAW AGENT DATA
    root_agent = await create_agent_from_structure(agent_structure)

    #### EXECUTE THE ROOT AGENT ####

    # # NEUTRAL case
    # user_input = "What is the weather?"

    # SUCCESS case
    # user_input = "Happy Happy Happy"

    # FAILURE case
    user_input = "I am sad..."


    print ("[USER INPUT]: ", user_input)

    await execute_agent(
        root_agent,
        user_input
    )


asyncio.run(main())
