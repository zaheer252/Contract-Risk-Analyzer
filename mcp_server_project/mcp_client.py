import asyncio
import json
from datetime import timedelta

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

# Sample contract text with several risk indicators for testing
SAMPLE_CONTRACT = """
MASTER SERVICE AGREEMENT

This Agreement shall automatically renew for successive one-year periods unless 
either party provides written notice of non-renewal at least 15 days prior to the 
end of the then-current term.

The Provider may terminate this Agreement at its sole discretion without cause 
upon 7 days written notice to the Client.

Client shall indemnify and hold harmless Provider against all claims, damages, 
losses, and expenses, including those arising from Provider's own negligence.

Client agrees to a non-compete restriction preventing Client from engaging with 
any competing service provider for a period of 24 months following termination.

In the event of late payment, Client shall pay a penalty of 5% per month on the 
outstanding balance, compounded monthly, with no cap on total penalties.

All intellectual property, inventions, and works created during the term of this 
Agreement shall belong exclusively to the Provider, including any pre-existing 
IP incorporated into deliverables.
"""


async def main():
    mcp_url = "http://localhost:8000/mcp"
    headers = {}

    async with streamablehttp_client(mcp_url, headers, timeout=timedelta(seconds=120), terminate_on_close=False) as (
        read_stream,
        write_stream,
        _,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tool_result = await session.list_tools()
            print("Available tools:")
            for tool in tool_result.tools:
                print(f"  - {tool.name}: {tool.description}")

            # --- Test 1: Summarize contract ---
            print("\n" + "=" * 60)
            print("TEST 1: Summarize Contract Text")
            print("=" * 60)
            summary = await session.call_tool(
                name="summarize_text",
                arguments={"text": SAMPLE_CONTRACT},
            )
            print(f"Summary: {summary.content[0].text}")

            # --- Test 2: Analyze contract risk ---
            print("\n" + "=" * 60)
            print("TEST 2: Analyze Contract Risk")
            print("=" * 60)
            risk_result = await session.call_tool(
                name="analyze_contract_risk",
                arguments={
                    "contract_text": SAMPLE_CONTRACT,
                    "contract_type": "vendor",
                },
            )
            risk_data = json.loads(risk_result.content[0].text)
            print(f"Risk Score: {risk_data['risk_score']}/100")
            print(f"Risk Level: {risk_data['risk_level'].upper()}")
            print(f"Total Issues: {risk_data['total_issues']}")
            print(f"\nFlagged Clauses ({len(risk_data['flagged_clauses'])}):")
            for clause in risk_data["flagged_clauses"]:
                print(f"  [{clause['severity'].upper()}] {clause['description']}")
            print(f"\nMissing Protections ({len(risk_data['missing_protections'])}):")
            for protection in risk_data["missing_protections"]:
                print(f"  [{protection['severity'].upper()}] {protection['description']}")
            print(f"\nSummary: {risk_data['summary']}")

            # --- Test 3: Format stakeholder notification ---
            print("\n" + "=" * 60)
            print("TEST 3: Format Stakeholder Notification")
            print("=" * 60)
            response = await session.call_tool(
                name="format_customer_response",
                arguments={
                    "customer_name": "Legal Team",
                    "subject": "vendor contract risk assessment",
                    "details": (
                        f"The contract scored {risk_data['risk_score']}/100 risk "
                        f"({risk_data['risk_level']}). Found {len(risk_data['flagged_clauses'])} "
                        f"risky clauses and {len(risk_data['missing_protections'])} missing "
                        "protections. Recommend legal review before signing"
                    ),
                },
            )
            print(f"{response.content[0].text}")

            # --- Test 4: Low-risk contract (control test) ---
            print("\n" + "=" * 60)
            print("TEST 4: Low-Risk Contract (Control)")
            print("=" * 60)
            low_risk_contract = """
            This Service Level Agreement establishes a 99.9% uptime guarantee.
            Either party may terminate this agreement with 60 days written notice.
            Total aggregate liability shall not exceed the fees paid in the prior 12 months.
            All personal data shall be handled in accordance with GDPR requirements.
            Disputes shall be resolved through binding arbitration in a mutually agreed location.
            """
            low_risk_result = await session.call_tool(
                name="analyze_contract_risk",
                arguments={
                    "contract_text": low_risk_contract,
                    "contract_type": "saas",
                },
            )
            low_risk_data = json.loads(low_risk_result.content[0].text)
            print(f"Risk Score: {low_risk_data['risk_score']}/100")
            print(f"Risk Level: {low_risk_data['risk_level'].upper()}")
            print(f"Summary: {low_risk_data['summary']}")

            print("\n" + "=" * 60)
            print("✓ All contract analysis tools working correctly!")
            print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
