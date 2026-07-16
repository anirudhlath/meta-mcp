#!/bin/bash
# Meta MCP Server Installation Script
# Installs dependencies and sets up a container runtime + Qdrant for local
# development. Does NOT touch your Claude Desktop / Claude Code config --
# it prints the JSON snippet to add yourself (see the end of this script).

set -e

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}Meta MCP Server Installation${NC}"
echo "This script installs dependencies and sets up a container runtime for Qdrant."
echo ""

# Check platform
PLATFORM=$(uname -s)
ARCH=$(uname -m)

echo -e "${YELLOW}Platform: $PLATFORM $ARCH${NC}"

# Check if we're on macOS
if [[ "$PLATFORM" != "Darwin" ]]; then
    echo -e "${YELLOW}Note: Apple Container Framework is only available on macOS${NC}"
    echo -e "${YELLOW}Will use Docker as container runtime${NC}"
fi

# Check Python/UV
if ! command -v uv &> /dev/null; then
    echo -e "${RED}Error: uv package manager not found${NC}"
    echo "Please install uv from: https://docs.astral.sh/uv/getting-started/installation/"
    echo "(via pipx: pipx install uv)"
    exit 1
fi

echo -e "${GREEN}✓ uv found${NC}"

# Install Python dependencies
echo -e "${YELLOW}Installing Python dependencies...${NC}"
uv sync --extra dev

# Detect and setup container runtime
echo -e "${YELLOW}Detecting container runtime...${NC}"

DOCKER_AVAILABLE=false
APPLE_CONTAINER_AVAILABLE=false

# Check Docker
if command -v docker &> /dev/null && docker info &> /dev/null 2>&1; then
    DOCKER_AVAILABLE=true
    echo -e "${GREEN}✓ Docker detected and running${NC}"
fi

# Check Apple Container (macOS only)
if [[ "$PLATFORM" == "Darwin" && "$ARCH" == "arm64" ]]; then
    if command -v container &> /dev/null; then
        APPLE_CONTAINER_AVAILABLE=true
        echo -e "${GREEN}✓ Apple Container Framework detected${NC}"
    fi
fi

# Determine runtime to use
RUNTIME=""
if [[ "$APPLE_CONTAINER_AVAILABLE" == true ]]; then
    RUNTIME="apple"
    echo -e "${BLUE}Selected runtime: Apple Container Framework${NC}"
elif [[ "$DOCKER_AVAILABLE" == true ]]; then
    RUNTIME="docker"
    echo -e "${BLUE}Selected runtime: Docker${NC}"
else
    echo -e "${YELLOW}No container runtime found.${NC}"
    echo "Meta MCP still works without one -- resilient init means tool selection"
    echo "(vector/LLM/RAG routing) is simply unavailable until Qdrant is reachable."
    echo ""
    echo "To enable it, install one of the following:"
    echo "  - Docker: https://docs.docker.com/get-docker/"
    if [[ "$PLATFORM" == "Darwin" && "$ARCH" == "arm64" ]]; then
        echo "  - Apple Container Framework: https://github.com/apple/container"
    fi
    RUNTIME="none"
fi

# Setup container runtime + start Qdrant
if [[ "$RUNTIME" == "apple" ]]; then
    echo -e "${YELLOW}Setting up Apple Container Framework...${NC}"
    ./scripts/setup-apple-container.sh
    ./scripts/qdrant-apple-container.sh start
elif [[ "$RUNTIME" == "docker" ]]; then
    echo -e "${YELLOW}Setting up Docker containers...${NC}"
    docker-compose pull qdrant
    docker-compose up -d qdrant
fi

# Test installation
echo -e "${YELLOW}Testing installation...${NC}"
if timeout 10 uv run meta-mcp health &> /dev/null; then
    echo -e "${GREEN}✓ Installation test passed${NC}"
else
    echo -e "${YELLOW}⚠ Installation test inconclusive (this is often normal without Qdrant/LM Studio running)${NC}"
fi

PROJECT_DIR="$(pwd)"

# Determine where Claude Desktop's config lives, for reference only -- this
# script never writes to it.
CONFIG_FILE="$HOME/.config/claude-desktop/claude_desktop_config.json"
if [[ "$PLATFORM" == "Darwin" ]]; then
    CONFIG_FILE="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
fi

echo ""
echo -e "${GREEN}Installation Complete!${NC}"
echo ""
echo "Next step: add Meta MCP to your MCP client yourself. This script does not"
echo "modify your Claude Desktop / Claude Code config -- merge this snippet into:"
echo -e "${BLUE}  $CONFIG_FILE${NC}"
echo "(Claude Code: add an equivalent entry to .mcp.json in your project, or"
echo "run 'claude mcp add' -- see the Claude Code docs.)"
echo ""
cat <<EOF
{
  "mcpServers": {
    "meta-mcp": {
      "command": "uv",
      "args": [
        "run",
        "--project",
        "$PROJECT_DIR",
        "meta-mcp",
        "serve",
        "--mcp-servers-json",
        "/absolute/path/to/your/mcp-servers.json"
      ]
    }
  }
}
EOF
echo ""
echo "Replace the --mcp-servers-json path with your child-server config (Claude"
echo "Desktop format), then restart your MCP client."
echo ""
echo "Useful commands:"
echo "  - Dashboard mode:     ./scripts/start-meta-mcp.sh --web-ui"
echo "  - Health check:       uv run meta-mcp health"
echo "  - View logs:          tail -f logs/meta-server.log"
if [[ "$RUNTIME" == "apple" ]]; then
    echo "  - Manage Qdrant:      ./scripts/qdrant-apple-container.sh status"
elif [[ "$RUNTIME" == "docker" ]]; then
    echo "  - Manage Qdrant:      docker-compose ps"
fi
