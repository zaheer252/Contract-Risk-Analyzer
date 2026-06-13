from strands import Agent, tool
from strands_tools import calculator
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands.models import BedrockModel

app = BedrockAgentCoreApp()


# -------------------------------
# TOOL
# -------------------------------
@tool
def weather(city: str):
    print("Weather tool called with:", city)

    if city.lower() == "athens":
        return "The weather in Athens is very sunny."
    
    return f"The weather in {city} is sunny."


# -------------------------------
# MODEL (eu-north-1 FIX)
# -------------------------------
model = BedrockModel(
    model_id="arn:aws:bedrock:eu-north-1:715840489033:inference-profile/amazon.nova-pro-v1:0",
    region_name="eu-north-1"
)


# -------------------------------
# AGENT
# -------------------------------
agent = Agent(
    model=model,
    tools=[calculator, weather],
    system_prompt="""
You are an enterprise contract analysis assistant.

- Use calculator for numeric operations (e.g., liability caps, penalty calculations)
- Use weather tool for weather queries
- When asked to review a contract, analyze it for:
  - Risky clauses (auto-renewal, unlimited liability, broad indemnification)
  - Missing protections (no SLA, no termination clause, no data protection)
  - Financial exposure (uncapped penalties, hidden fees)
- Provide clear risk assessments with actionable recommendations
- Prefer direct, structured answers
"""
)


# -------------------------------
# ENTRYPOINT
# -------------------------------
@app.entrypoint
def strands_agent_bedrock(payload):
    user_input = payload.get("prompt")
    print("User input:", user_input)

    response = agent(user_input)

    try:
        return response.message['content'][0]['text']
    except Exception:
        return str(response)


if __name__ == "__main__":
    app.run()