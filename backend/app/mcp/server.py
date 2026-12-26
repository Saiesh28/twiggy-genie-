from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

from backend.app.mcp.auth import TwiggyTokenVerifier
from backend.app.mcp.tools import CommerceTools
from backend.app.core.config import get_settings


auth_settings = AuthSettings(
    # This server verifies its own Supabase/app JWTs; it does not issue OAuth tokens.
    issuer_url="https://auth.twiggy-genie.local",
    resource_server_url=None,
    required_scopes=["commerce"],
    validate_token_resource=False,
)

mcp_server = MCPServer(
    name="twiggy-genie-commerce",
    title="Twiggy Genie Commerce",
    description="Authenticated food catalogue, cart, checkout, and order tracking tools.",
    version="1.0.0",
    token_verifier=TwiggyTokenVerifier(),
    auth=auth_settings,
)
commerce_tools = CommerceTools()
commerce_tools.register(mcp_server)

# Keep the MCP transport on the exact /mcp route. For local Inspector use, the
# SDK's localhost DNS-rebinding allowlist remains enabled. Deployments can set
# MCP_HTTP_HOST to 0.0.0.0 and constrain access at their trusted reverse proxy.
mcp_http_app = mcp_server.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=False,
    json_response=False,
    host=get_settings().mcp_http_host,
)

# Standalone deployment target; the combined FastAPI app mounts this same ASGI app.
app = mcp_http_app
